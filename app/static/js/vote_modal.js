/*
 * Modal voting pengganti vote.html.
 *
 * Dibuka dengan: window.dispatchEvent(new CustomEvent('vote:open', { detail: { event, team } }))
 * atau dari tautan deep link /events/{id}/vote/{team}.
 *
 * Harga, syarat efek, dan sensor pesan hanya dihitung di backend. Nilai di sini
 * hanya estimasi untuk tampilan. Animasi dan ticker hanya berasal dari frame
 * SSE type "support" yang dikirim backend setelah pembayaran terkonfirmasi.
 */
// Dipakai tombol Vote di mana pun: buka modal tanpa pindah halaman.
function openVoteModal(team, event) {
  if (!team || !event) return;
  if (!event.is_voting_open) return;
  window.dispatchEvent(new CustomEvent('vote:open', { detail: { event, team } }));
}

// Katalog gift (nama, level, syarat vote, durasi) datang dari backend:
// event.vote_effects. Ikon SVG dirender sekali oleh Jinja (<template data-gift>).
const SUPPORT_MAX = 150;
// Gift yang tampil di kategori "Sultan".
const SULTAN_CODES = ['roket', 'phoenix', 'naga'];

function giftIcon(animation) {
  const tpl = document.querySelector('template[data-gift="' + animation + '"]');
  return tpl ? tpl.innerHTML : '';
}

function voteModal() {
  return {
    open: false,
    event: null,
    team: null,
    form: { name: '', message: '', email: '', phone: '', qty: 1, effect: '', method: 'SP' },
    payment: null,
    // Sumber kebenaran panel status. `payment` hanya respons pembuatan invoice.
    // order: { id, status, inquiry_state, needs_manual_review, payment_url, votes, token }
    order: null,
    isChecking: false,
    hasCheckedStatus: false,
    reconcileVerdict: '',
    pollTimer: null,
    pollCount: 0,
    error: '',
    isLoading: false,
    isNavigating: false,
    idempotencyKey: '',
    lastFocus: null,

    init() {
          window.addEventListener('vote:open', (e) => this.show(e.detail || {}));
          window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.open) this.close(); });
          // Pause polling & SSE saat tab hidden; resume saat visible.
          this._visibilityHandler = () => {
            if (document.hidden) {
              this.stopPolling();
              if (this._supportFeed?.source) this._supportFeed.source.close();
            } else if (this.open && this.order?.status === 'PENDING') {
              this.startPolling();
              if (this._supportFeed?.init) this._supportFeed.init(this.event?.id, this._supportFeed.catalog, this._supportFeed.eventName);
            }
          };
          document.addEventListener('visibilitychange', this._visibilityHandler);
          // Setiap perubahan isi pesanan adalah invoice berbeda: kunci idempotensi
          // harus dibuat ulang agar retry tidak mengembalikan invoice lama.
          for (const field of ['qty', 'effect', 'message', 'name', 'phone']) {
            this.$watch('form.' + field, () => {
              if (!this.payment && !this.orderUnresolved) this.idempotencyKey = '';
            });
          }
          this.$watch('form.qty', () => this.enforceEffectRule());
          const params = new URLSearchParams(window.location.search);
          if (params.get('payment')) this.checkReturn(params.get('payment'), params.get('t'));
        },

    show({ event, team }) {
              if (!event || !team) return;
              const changedTarget = this.event?.id !== event.id || this.team?.id !== team.id;
              this.lastFocus = document.activeElement;
              this.event = event;
              this.team = team;
              this.resetCheckoutState();
              if (changedTarget) this.idempotencyKey = '';
              if (!changedTarget) this.restoreOrder();
              this.open = true;
              document.body.style.overflow = 'hidden';
              this.form.method = 'SP'; // Hardcode QRIS; backend handles SP→SQ→NQ fallback transparently
              // Setelah restore (kalau ada), cek status backend SEBELUM mengunci form.
              // Bila status non-PENDING → forgetOrder() + biarkan form tampil.
              if (this.order) {
                this.checkStatus().then(() => {
                  if (this.order && this.order.status !== 'PENDING') {
                    this.forgetOrder();
                    this.order = null;
                  }
                });
              }
              // init support feed (ticker + SSE) untuk event ini
              if (event?.id) {
                this._supportFeed = supportFeed(event.id, event.vote_effects || [], event.name || '');
                this._supportFeed.init();
              }
              this.$nextTick(() => document.getElementById('vote-modal-name')?.focus());
            },

    // Reset state pesanan tanpa menyentuh penyimpanan atau order yang dipulihkan.
    resetCheckoutState() {
      this.stopPolling();
      this.error = '';
      this.isChecking = false;
      this.hasCheckedStatus = false;
      this.reconcileVerdict = '';
      this.order = null;
      this.payment = null;
    },

    close() {
          if (this.isLoading) return;
          this.stopPolling();
          if (this._visibilityHandler) {
            document.removeEventListener('visibilitychange', this._visibilityHandler);
            this._visibilityHandler = null;
          }
          if (this._supportFeed) {
            this._supportFeed.destroy?.();
            this._supportFeed = null;
          }
          this.open = false;
          document.body.style.overflow = '';
          if (this.lastFocus && this.lastFocus.focus) this.lastFocus.focus();
        },


    get allEffects() { return this.event?.vote_effects || []; },
    // Kategori Sultan: paket tier tertinggi, ditampilkan terpisah.
    get sultanGifts() { return this.allEffects.filter(g => SULTAN_CODES.includes(g.code)); },
    get regularGifts() { return this.allEffects.filter(g => !SULTAN_CODES.includes(g.code)); },
    giftIcon(animation) { return giftIcon(animation); },
    get pricePerVote() { return Number(this.event?.price_per_vote || 0); },
    get votingAmount() {
      // Gunakan data dari backend jika ada, fallback ke perhitungan lokal untuk tampilan awal
      return this.payment?.voting_amount ?? (this.pricePerVote * (Number(this.form.qty) || 0));
    },
    get serviceFee() {
      // Gunakan data dari backend jika ada, fallback ke perhitungan lokal untuk tampilan awal
      return this.payment?.service_fee ?? Math.round(this.votingAmount * 0.007);
    },
    get totalAmount() {
      // Gunakan data dari backend jika ada, fallback ke perhitungan lokal untuk tampilan awal
      return this.payment?.total_amount ?? this.votingAmount + this.serviceFee;
    },
    // Backward compatibility: total dihitung dari votingAmount + serviceFee
    get total() { return this.totalAmount; },
    get messageLeft() { return SUPPORT_MAX - (this.form.message || '').length; },
    get votingOpen() {
      if (!this.event?.is_voting_open) return false;
      const now = Date.now();
      return (!this.event.opens_at || now >= Date.parse(this.event.opens_at)) &&
        (!this.event.closes_at || now <= Date.parse(this.event.closes_at));
    },

    // Gift = paket bundling. Klik = beli paket itu sekaligus memilih bonus efek.
    toggleEffect(effect) {
      if (this.form.effect === effect.code) {
        this.form.effect = '';
        return;
      }
      this.form.effect = effect.code;
      this.setQty(effect.votes);
    },
    // Jika qty diubah manual, pilihan gift dilepas agar tidak ada paket yang tidak cocok.
    enforceEffectRule() {
      const current = this.allEffects.find(e => e.code === this.form.effect);
      if (current && Number(this.form.qty) !== current.votes) this.form.effect = '';
    },

    setQty(value) {
      const n = Math.floor(Number(value));
      this.form.qty = Number.isFinite(n) ? Math.min(10000, Math.max(1, n)) : 1;
    },
    incrementQty() { this.setQty((Number(this.form.qty) || 0) + 1); },
    decrementQty() { this.setQty((Number(this.form.qty) || 1) - 1); },

    validate() {
      const f = this.form;
      if (!this.votingOpen) return 'Voting sedang tidak tersedia.';
      if (!f.name.trim()) return 'Nama pendukung wajib diisi.';
      if (f.name.trim().length > 100) return 'Nama pendukung maksimal 100 karakter.';
      if (f.message.length > SUPPORT_MAX) return 'Pesan dukungan maksimal 150 karakter.';
      if (!/^\d{9,13}$/.test(f.phone)) return 'Isi nomor WhatsApp dengan benar (9-13 angka).';
      f.email = f.email.trim();
      if (f.email.length > 50 || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) {
        return 'Isi alamat email yang valid (maksimal 50 karakter) untuk pembayaran.';
      }
      if (!Number.isInteger(Number(f.qty)) || f.qty < 1 || f.qty > 10000) return 'Jumlah vote harus antara 1 dan 10.000.';
      if (!f.method) return 'Pilih metode pembayaran terlebih dahulu.';
      return '';
    },

    submit() {
      // Invoice yang sudah punya tautan bayar tidak boleh diganti diam-diam.
      if (this.isLoading || this.payment?.payment_url || this.formLocked) return;
      this.error = this.validate();
      if (this.error) return;
      this.createInvoice();
    },

    async createInvoice() {
      this.isLoading = true;
      this.error = '';
      try {
        this.idempotencyKey ||= crypto.randomUUID();
        const f = this.form;
        const res = await fetch('/api/v1/payments', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Idempotency-Key': this.idempotencyKey },
          body: JSON.stringify({
            event_id: this.event.id, team_id: this.team.id, qty: Number(f.qty),
            supporter_name: f.name.trim(), supporter_email: f.email,
            supporter_phone: '+62' + f.phone, is_anonymous: false,
            payment_method: f.method,
            support_message: f.message.trim() || null,
            effect_code: f.effect || null,
          }),
        });
        let body = null;
        try {
          body = await res.json();
        } catch {
          // Respons non-JSON (mis. 'Internal Server Error' plain-text dari platform
          // deploy): jangan tampilkan pesan SyntaxError teknis ke pendukung.
          throw new Error('Pembayaran belum dapat dibuat. Silakan coba lagi beberapa saat.');
        }
        if (!res.ok || !body.success) {
          // Guard backend menolak tagihan kedua: pesanan lama tetap dipegang.
          throw new Error(body.message || 'Pembayaran belum dapat dibuat. Silakan coba lagi.');
        }
        this.payment = body.data;
        if (body.data.status === 'SUCCESS') {
          // Pesanan selesai: tidak ada tautan bayar yang perlu dibuka.
          this.adoptOrder(body.data);
          this.stopPolling();
          return;
        }
        if (body.data.is_existing_order || (body.data.status === 'PENDING' && !body.data.payment_url)) {
          // Hasil inquiry tidak pasti atau pesanan lama: pertahankan pesanan dan tunjukkan status.
          this.adoptOrder(body.data);
          return;
        }
        // Satu klik: invoice berhasil dibuat langsung diarahkan ke halaman Duitku.
        this.goToPayment();
      } catch (err) {
        this.error = err.message || 'Tidak dapat menghubungi layanan pembayaran.';
      } finally {
        this.isLoading = false;
      }
    },

    goToPayment() {
              const url = this.order?.payment_url || this.payment?.payment_url;
              if (this.isNavigating || !url) {
                if (this.order?.id) {
                  // URL hilang/kadaluarsa: cek status ulang ke provider.
                  this.reconcileOrder();
                } else {
                  this.error = 'Tautan pembayaran tidak tersedia. Klik "Periksa Status Pesanan" atau coba buat tagihan baru.';
                }
                return;
              }
              this.isNavigating = true;
              this.close();
              // Jika navigasi gagal atau pengguna kembali, reset isNavigating agar tombol tidak stuck disabled.
              setTimeout(() => { this.isNavigating = false; }, 5000);
              window.location.href = url;
            },

    // Panel status membaca order, bukan payment.
    orderFrom(data) {
          if (!data || !data.id) return null;
          const prev = this.order?.id === data.id ? this.order : null;
          const phoneRaw = String(this.form.phone || '').replace(/^0+/, '');
          return {
            id: data.id,
            status: data.status,
            inquiry_state: data.inquiry_state || null,
            needs_manual_review: Boolean(data.needs_manual_review),
            payment_url: data.payment_url || null,
            votes: Number(data.votes || 0),
            voting_amount: Number(data.voting_amount || 0),
            service_fee: Number(data.service_fee || 0),
            total_amount: Number(data.total_amount || 0),
            supporter_name: data.supporter_name || prev?.supporter_name || this.form.name || '',
            supporter_phone: data.supporter_phone || prev?.supporter_phone || (phoneRaw ? ('08' + phoneRaw) : '') || '',
            status_token: data.status_token || (this.order?.id === data.id ? this.order.status_token : ''),
            expires_at: data.expires_at || null,
          };
        },

    get orderUnresolved() {
      return Boolean(this.order && this.order.status === 'PENDING');
    },

    // Selama pesanan unresolved, form dan metode pembayaran dikunci.
    get formLocked() {
      return this.orderUnresolved;
    },

    get canStartNewInvoice() {
      return this.reconcileVerdict === 'ABSENT_CONFIRMED';
    },

    // Pesanan baru dipakai hanya bila tidak ada pesanan unresolved yang dipegang.
    adoptOrder(data) {
      if (this.orderUnresolved && this.order.id !== data?.id) return;
      const order = this.orderFrom(data);
      if (!order) return;
      this.order = order;
      this.reconcileVerdict = '';
      this.rememberOrder();
      if (order.status === 'PENDING') this.startPolling();
    },

    storageKey() { return 'rvd.checkout.' + this.event.id + '.' + this.team.id; },

    rememberOrder() {
                  if (!this.order?.id || !this.order?.status_token) return;
                  try {
                    sessionStorage.setItem(this.storageKey(), JSON.stringify({
                      paymentId: this.order.id,
                      token: this.order.status_token,
                      idempotencyKey: this.idempotencyKey,
                      savedAt: Date.now(),
                      votes: this.order.votes || 0,
                      expires_at: this.order.expires_at || null,
                      payment_url: this.order.payment_url || null,
                      status: this.order.status,
                      // Snapshot form (qty, effect, method) — BUKAN kontak PII.
                      formSnapshot: {
                        qty: this.form.qty,
                        effect: this.form.effect,
                        method: this.form.method,
                      },
                    }));
                  } catch (_) {}
                },

    // Hanya paymentId, token, idempotencyKey, status, snapshot form, dan stempel waktu. Tidak ada kontak PII.
                restoreOrder() {
                  let saved = null;
                  try {
                    saved = JSON.parse(sessionStorage.getItem(this.storageKey()) || 'null');
                  } catch (_) {
                    saved = null;
                  }
                  if (!saved || !saved.paymentId || !saved.token) return;
                  if (!saved.savedAt || Date.now() - Number(saved.savedAt) > 24 * 60 * 60 * 1000) {
                    this.forgetOrder();
                    return;
                  }
                  // Jika expires_at sudah lewat, jangan restore order (payment_url sudah tidak valid).
                  // Guard non-numerik: Number(null/string) → NaN, Number.isFinite(exp) menangani itu.
                  const exp = Number(saved.expires_at);
                  if (saved.expires_at && Number.isFinite(exp) && Date.now() > exp) {
                    this.forgetOrder();
                    return;
                  }
                  this.order = {
                    id: saved.paymentId,
                    token: saved.token,
                    status_token: saved.token,
                    status: saved.status || 'PENDING',
                    inquiry_state: null,
                    needs_manual_review: false,
                    payment_url: saved.payment_url || null,
                    votes: saved.votes || 0,
                    supporter_name: saved.supporter_name || '',
                    supporter_phone: saved.supporter_phone || '',
                    expires_at: saved.expires_at || null,
                  };
                  if (saved.idempotencyKey) this.idempotencyKey = saved.idempotencyKey;
                  this.reconcileVerdict = '';
                  // Jalankan polling setelah restore (konsisten dengan adoptOrder js:313)
                  if (this.order.status === 'PENDING') this.startPolling();
                },

    forgetOrder() { try { sessionStorage.removeItem(this.storageKey()); } catch (_) {} },

    // Baca status lokal dari backend. Tidak pernah memanggil Duitku langsung.
                async checkStatus() {
                  const order = this.order;
                  if (!order?.id || !(order.status_token || order.token)) return;
                  const token = order.status_token || order.token;
                  try {
                    const res = await fetch('/api/v1/payments/' + encodeURIComponent(order.id)
                      + '/status?t=' + encodeURIComponent(token));
                    if (res.status === 403) {
                      this.error = 'Tautan status tidak valid. Buka dari perangkat asal atau hubungi bantuan.';
                      this.order = null;
                      this.stopPolling();
                      this.forgetOrder();
                      return;
                    }
                    const body = await res.json();
                    if (!res.ok || !body.success) return;
                    this.hydrateForm(body.data);
                    this.order = this.orderFrom(body.data);
                    this.rememberOrder();
                    this.error = '';
                    if (this.order.status === 'SUCCESS') {
                      this.stopPolling();
                      this.forgetOrder(); // F4: order sukses tidak dipulihkan jadi PENDING lagi
                      return;
                    }
                    if (this.order.status !== 'PENDING') this.stopPolling();
                  } catch (_) {
                    // Gangguan jaringan bukan perubahan status: order dipertahankan.
                  }
                },

        // Isi ulang form dari backend; telepon dikembalikan tanpa awalan +62.
        hydrateForm(data) {
          if (!data) return;
          if (!this.form.name && data.supporter_name) this.form.name = data.supporter_name;
          if (!this.form.email && data.supporter_email) this.form.email = data.supporter_email;
          if (!this.form.message && data.support_message) this.form.message = data.support_message;
          const phone = String(data.supporter_phone || '').replace(/^\+?62/, '').replace(/^0+/, '');
          if (!this.form.phone && phone) this.form.phone = phone;
          if (!this.form.qty && data.qty) this.form.qty = Number(data.qty);
          if (!this.form.effect && data.effect_code) this.form.effect = data.effect_code;
          const method = data.payment_channel || (data.duitku_payment_method || '').toUpperCase();
          if (!this.form.method && method) this.form.method = method;
        },

        // Polling lokal 8 detik: hanya GET /status, berhenti setelah ~10 menit.
        startPolling() {
                  this.stopPolling();
                  if (typeof setInterval !== 'function') return;
                  if (document.hidden) return;
                  this.pollCount = 0;
                  this.pollIntervalMs = 8000;
                  const tick = () => {
                    if (!this.open || !this.order || this.order.status !== 'PENDING' || document.hidden) {
                      this.stopPolling();
                      return;
                    }
                    this.pollCount += 1;
                    if (this.pollCount > 75) { this.stopPolling(); return; }
                    this.checkStatus();
                    this.pollIntervalMs = Math.min(this.pollIntervalMs * 2, 60000);
                    this.pollTimer = setTimeout(tick, this.pollIntervalMs);
                  };
                  this.pollTimer = setTimeout(tick, this.pollIntervalMs);
                },

                stopPolling() { clearInterval(this.pollTimer); clearTimeout(this.pollTimer); this.pollTimer = null; },

        // Aksi eksplisit: satu cek ke provider lewat backend (bukan dari browser).
                                async reconcileOrder() {
                                  if (this.isChecking || !this.order?.id) return;
                                  const order = this.order;
                                  const token = order.status_token || order.token;
                                  this.isChecking = true;
                                  try {
                                    const res = await fetch('/api/v1/payments/' + encodeURIComponent(order.id)
                                      + '/reconcile?t=' + encodeURIComponent(token), { method: 'POST' });
                                    if (res.status === 403) {
                                      this.error = 'Tautan status tidak valid. Buka dari perangkat asal atau hubungi bantuan.';
                                      return;
                                    }
                                    const body = await res.json().catch(() => ({}));
                                                        if (!res.ok || !body.success) {
                                                          // Cek gagal bukan berarti pembayaran gagal: status order tidak diubah.
                                                          this.error = body.message || 'Status pesanan belum dapat diperiksa. Coba lagi nanti.';
                                                          return;
                                                        }
                                                        this.hydrateForm(body.data);
                                                        this.order = this.orderFrom(body.data);
                                                        this.rememberOrder();
                                                        this.reconcileVerdict = body.data.reconcile_verdict || '';
                                                        this.hasCheckedStatus = true;
                                    this.error = '';
                                    if (this.order.status === 'SUCCESS') {
                                      this.stopPolling();
                                      this.forgetOrder(); // F4: order sukses tidak dipulihkan jadi PENDING lagi
                                    }
                                  } catch (_) {
                                    this.error = 'Status pesanan belum dapat diperiksa. Coba lagi nanti.';
                                  } finally {
                                    this.isChecking = false;
                                  }
                                },

        startNewInvoice() {
                      this.stopPolling();
                      this.order = null;
                      this.payment = null;
                      this.reconcileVerdict = '';
                      this.hasCheckedStatus = false;
                      this.isNavigating = false;
                      this.forgetOrder();
                      this.idempotencyKey = '';
                      this.error = '';
                      // Bersihkan form agar tidak menampilkan data transaksi sebelumnya (qty, gift, metode).
                      this.form.name = '';
                      this.form.email = '';
                      this.form.phone = '';
                      this.form.message = '';
                      this.form.qty = 1;
                      this.form.effect = '';
                      this.form.method = '';
                      this.$nextTick(() => document.getElementById('vote-modal-name')?.focus());
                    },

    // Kembali dari Duitku: token dari tautan kembali (return_url) diperiksa backend.
    // Tanpa token, backend menolak dan pelanggan melihat pesan tautan tidak valid.
    async checkReturn(paymentId, token) {
      if (this.order?.id !== paymentId) {
        this.order = {
          id: paymentId,
          token: token || '',
          status_token: token || '',
          status: 'PENDING',
          inquiry_state: null,
          needs_manual_review: false,
          payment_url: null,
          votes: 0,
        };
      }
      // Token dari tautan kembali dipakai untuk polling; idempotencyKey lama tetap.
      const storedToken = this.order.status_token || this.order.token;
      this.order.status_token = token || storedToken;
      this.order.token = token || storedToken;
      if (token) this.rememberOrder();
      await this.checkStatus();
      if (this.order?.status === 'SUCCESS') {
        this.close();
        const eventName = this.event?.name || this.getEventNameFromTarget();
        const teamName = this.team?.name || this.getTeamNameFromTarget();
        const eventId = this.event?.id || this.getEventIdFromTarget();
        const teamId = this.team?.id || this.getTeamIdFromTarget();
        window.dispatchEvent(new CustomEvent('payment:status', {
          detail: {
            eventName: eventName,
            teamName: teamName,
            eventId: eventId,
            teamId: teamId,
            status: 'SUCCESS',
            message: this.orderLabel,
            orderId: this.order.id,
            votes: this.order.votes,
            supporterName: this.order.supporter_name,
          }
        }));
        return;
      }
      if (this.order?.status === 'PENDING') this.startPolling();
    },

    getEventNameFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.event?.name || '';
        }
      } catch (_) {}
      return '';
    },

    getTeamNameFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.team?.name || '';
        }
      } catch (_) {}
      return '';
    },

    get orderLabel() {
              try {
                const o = this.order;
                if (!o) return 'Memuat status…';
                if (o.status === 'SUCCESS') return 'Pembayaran berhasil. Dukunganmu sudah dicatat.';
                if (this.reconcileVerdict === 'PRESENT') {
                  const exp = o.expires_at ? ' — Berlaku sampai ' + new Date(o.expires_at).toLocaleString('id-ID', {dateStyle: 'short', timeStyle: 'short'}) : '';
                  return 'Tagihan aktif. Silakan lanjutkan pembayaran.' + exp;
                }
                if (this.reconcileVerdict === 'ABSENT_CONFIRMED') return 'Tagihan sebelumnya tidak dibuat.';
                if (this.reconcileVerdict === 'INDETERMINATE') return 'Pembayaran belum kami temukan. Klik lagi kalau sudah membayar.';
                if (o.needs_manual_review) return 'Pesanan sedang diperiksa tim bantuan.';
                if (o.status === 'PENDING') {
                  return o.payment_url
                    ? 'Menunggu pembayaran.'
                    : 'Pesanan sedang kami periksa.';
                }
                return 'Pesanan belum selesai. Hubungi bantuan bila sudah membayar.';
              } catch (e) {
                              return 'Gagal memuat status';
                            }
            },

    get helpUrl() {
      const id = this.order?.id || '';
      const text = 'Halo, saya butuh bantuan untuk pesanan ' + id;
      return 'https://wa.me/6285602623817?text=' + encodeURIComponent(text);
    },

    getEventIdFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.event?.id || '';
        }
      } catch (_) {}
      return '';
    },

    getTeamIdFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.team?.id || '';
        }
      } catch (_) {}
      return '';
    },
  };
}

function paymentStatusModal() {
  return {
    open: false,
    eventName: '',
    teamName: '',
    eventId: '',
    teamId: '',
    status: '',
    message: '',
    orderId: '',
    votes: 0,
    supporterName: '',
    helpUrl: '',

    init() {
      window.addEventListener('payment:status', (e) => this.show(e.detail || {}));
      window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.open) this.close(); });
    },

    show({ eventName, teamName, eventId, teamId, status, message, orderId, votes, supporterName }) {
      this.eventName = eventName || '';
      this.teamName = teamName || '';
      this.eventId = eventId || this.getEventIdFromTarget() || '';
      this.teamId = teamId || this.getTeamIdFromTarget() || '';
      this.status = status || '';
      this.message = message || '';
      this.orderId = orderId || '';
      this.votes = Number(votes || 0);
      this.supporterName = supporterName || '';
      this.helpUrl = this.orderId ? 'https://wa.me/6285602623817?text=' + encodeURIComponent('Halo, saya butuh bantuan untuk pesanan ' + this.orderId) : '';
      this.open = true;
      document.body.style.overflow = 'hidden';
    },

    close() {
      this.open = false;
      document.body.style.overflow = '';
      this.$nextTick(() => this.reset());
    },

    closeAndOpenVoteModal() {
      this.close();
      if (this.eventId && this.teamId) {
        window.dispatchEvent(new CustomEvent('vote:open', { detail: { event: { id: this.eventId }, team: { id: this.teamId } } }));
      }
    },

    reset() {
      this.eventName = '';
      this.teamName = '';
      this.eventId = '';
      this.teamId = '';
      this.status = '';
      this.message = '';
      this.orderId = '';
      this.votes = 0;
      this.supporterName = '';
      this.helpUrl = '';
    },

    getEventIdFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.event?.id || '';
        }
      } catch (_) {}
      return '';
    },

    getTeamIdFromTarget() {
      try {
        const el = document.getElementById('vote-target-data');
        if (el) {
          const data = JSON.parse(el.textContent);
          return data.team?.id || '';
        }
      } catch (_) {}
      return '';
    },
  };
}

/*
 * Ticker dan antrean efek. Satu koneksi SSE per halaman, dedup per payment_id.
 * Ticker dan efek berjalan terpisah: efek tidak menghentikan ticker.
 */
function supportFeed(eventId, catalog, eventName) {
  return {
    queue: [],
    seen: new Set(),
    effectQueue: [],
    currentEffect: null,
    effectTimer: null,
    tickerRaf: null,
    offset: 0,
    catalog: catalog || [],
    eventName: eventName || '',
    source: null,
    init() {
      if (!eventId) return;
      this.startTicker();
      this.trackFooter();
      // Isi awal: dukungan terbaru yang sudah tersimpan (urut lama -> baru).
      fetch('/api/v1/events/' + encodeURIComponent(eventId) + '/support-feed')
        .then(res => res.json())
        .then(body => {
          if (!body.success || !Array.isArray(body.data)) return;
          body.data.slice().reverse().forEach(msg => this.push(msg, { silent: true }));
        })
        .catch(() => {});
      if (!('EventSource' in window)) return;
      this.source = new EventSource('/api/v1/leaderboard/stream?event_id=' + encodeURIComponent(eventId));
      this.source.onmessage = (e) => {
        let msg;
        try { msg = JSON.parse(e.data); } catch (_) { return; }
        if (msg.type === 'support') this.push(msg);
      };
    },
    push(msg, opts = {}) {
      if (!msg.payment_id || this.seen.has(msg.payment_id)) return;
      this.seen.add(msg.payment_id);
      if (this.seen.size > 500) this.seen.delete(this.seen.values().next().value);
      // Hanya data publik: nama, jumlah vote, tim, dan pesan. Tidak ada kontak.
      const name = msg.supporter_name || 'Pendukung';
      const votes = Number(msg.votes || 0).toLocaleString('id-ID');
      // Format: nama · jumlah vote · tim yang divote · pesan untuk tim.
      const parts = [name, votes + ' vote'];
      if (msg.team_name) parts.push('untuk ' + msg.team_name);
      if (msg.support_message) parts.push(msg.support_message);
      this.queue.push({ id: msg.payment_id, text: parts.join(' · ') });
      if (this.queue.length > 50) this.queue.shift();
      // Riwayat awal hanya mengisi ticker; animasi hanya untuk dukungan baru.
      if (msg.effect_code && !opts.silent) this.enqueueEffect(msg.effect_code, msg.payment_id);
    },
    enqueueEffect(code, id) {
      const gift = this.catalog.find(g => g.code === code);
      if (!gift) return; // kode tidak dikenal: tetap tampil di ticker, tanpa animasi
      this.effectQueue.push({ ...gift, id });
      if (this.effectQueue.length > 10) this.effectQueue.shift();
      if (!this.currentEffect) this.nextEffect();
    },
    nextEffect() {
      clearTimeout(this.effectTimer);
      this.currentEffect = this.effectQueue.shift() || null;
      if (!this.currentEffect) return;
      const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      // Satu gift berjalan penuh sebelum gift berikutnya; durasi dari katalog backend.
      this.effectTimer = setTimeout(() => this.nextEffect(), reduce ? 1200 : this.currentEffect.duration_ms);
    },
    get tickerItems() { return this.queue; },
        // Desktop: ticker menempel di dasar konten, berhenti tepat di atas footer.
        trackFooter() {
          if (!window.matchMedia || !window.matchMedia('(min-width: 701px)').matches) return;
          const footer = document.querySelector('.public-footer');
          const stage = this.$el || document.querySelector('.support-stage');
          if (!footer || !stage) return;
          this._footerSync = () => {
            const gap = window.innerHeight - footer.getBoundingClientRect().top;
            stage.style.bottom = (gap > 0 ? gap : 0) + 'px';
          };
          this._footerSync();
          window.addEventListener('scroll', this._footerSync, { passive: true });
          window.addEventListener('resize', this._footerSync);
        },
        // Ticker digeser lewat requestAnimationFrame (CSS animasi bisa dimatikan
        // oleh preferensi reduce-motion, sehingga teks terlihat diam).
        startTicker() {
          if (this.tickerRaf) return;
          let last = 0;
          const step = (now) => {
            const el = this.$refs?.track;
            if (el) {
              if (!last) last = now;
              this.offset -= (now - last) * 0.05;
              const half = el.scrollWidth / 2;
              if (half > 0 && this.offset <= -half) this.offset += half;
              el.style.transform = 'translateX(' + this.offset + 'px)';
            }
            last = now;
            this.tickerRaf = requestAnimationFrame(step);
          };
          this.tickerRaf = requestAnimationFrame(step);
        },
        stopTicker() {
          if (this.tickerRaf) {
            cancelAnimationFrame(this.tickerRaf);
            this.tickerRaf = null;
          }
        },
        destroy() {
          this.stopTicker();
          if (this.source) {
            this.source.close();
            this.source = null;
          }
          if (this._footerSync) {
            window.removeEventListener('scroll', this._footerSync);
            window.removeEventListener('resize', this._footerSync);
            this._footerSync = null;
          }
          if (this.effectTimer) {
            clearTimeout(this.effectTimer);
            this.effectTimer = null;
          }
        },
        giftIcon(animation) {
      const tpl = document.querySelector('template[data-gift="' + animation + '"]');
      return tpl ? tpl.innerHTML : '';
    },
  };
}
