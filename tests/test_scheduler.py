"""Tests for the standalone reconciliation script (Tahap 6)."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestReconcileScript:
    """Test the standalone reconciliation script logic."""

    @pytest.mark.asyncio
    async def test_main_no_credentials(self):
        """Should skip when Duitku credentials not configured."""
        from scripts.reconcile_duitku import main
        from app.core.config import settings

        with patch.object(settings, 'DUITKU_MERCHANT_CODE', ''):
            with patch.object(settings, 'DUITKU_API_KEY', ''):
                result = await main()

        assert result == 0

    @pytest.mark.asyncio
    async def test_main_mock_mode(self):
        """Should skip when mock mode enabled."""
        from scripts.reconcile_duitku import main
        from app.core.config import settings

        with patch.object(settings, 'MIDTRANS_MOCK_MODE', True):
            with patch.object(settings, 'MIDTRANS_SERVER_KEY', ''):
                with patch.object(settings, 'DUITKU_MERCHANT_CODE', 'test'):
                    with patch.object(settings, 'DUITKU_API_KEY', 'test'):
                        result = await main()

        assert result == 0

    @pytest.mark.asyncio
    async def test_main_redis_not_available(self):
        """Should skip when Redis not available."""
        from scripts.reconcile_duitku import main
        from app.core.config import settings

        with patch.object(settings, 'DUITKU_MERCHANT_CODE', 'test_merchant'):
            with patch.object(settings, 'DUITKU_API_KEY', 'test_key'):
                with patch.object(settings, 'MIDTRANS_MOCK_MODE', False):
                    with patch.object(settings, 'MIDTRANS_SERVER_KEY', ''):
                        with patch('scripts.reconcile_duitku.cache_service._get_redis', return_value=None):
                            result = await main()

        assert result == 0

    @pytest.mark.asyncio
    async def test_main_lock_not_acquired(self):
        """Should skip when another reconciliation is running."""
        from scripts.reconcile_duitku import main
        from app.core.config import settings

        mock_redis = AsyncMock()
        mock_redis.set.return_value = False  # Lock not acquired

        with patch.object(settings, 'DUITKU_MERCHANT_CODE', 'test_merchant'):
            with patch.object(settings, 'DUITKU_API_KEY', 'test_key'):
                with patch.object(settings, 'MIDTRANS_MOCK_MODE', False):
                    with patch.object(settings, 'MIDTRANS_SERVER_KEY', ''):
                        with patch('scripts.reconcile_duitku.cache_service._get_redis', return_value=mock_redis):
                            result = await main()

        assert result == 0
        mock_redis.set.assert_called_once()


class TestReconcilePendingDuitkuPayments:
    """Test the reconciliation logic."""

    @pytest.mark.asyncio
    async def test_reconcile_no_credentials(self):
        """Should skip when credentials not configured."""
        from scripts.reconcile_duitku import reconcile_pending_duitku_payments
        from app.core.config import settings

        with patch.object(settings, 'DUITKU_MERCHANT_CODE', ''):
            with patch.object(settings, 'DUITKU_API_KEY', ''):
                result = await reconcile_pending_duitku_payments()

        assert result == 0

    @pytest.mark.asyncio
    async def test_reconcile_mock_mode(self):
        """Should skip when mock mode enabled."""
        from scripts.reconcile_duitku import reconcile_pending_duitku_payments
        from app.core.config import settings

        with patch.object(settings, 'MIDTRANS_MOCK_MODE', True):
            with patch.object(settings, 'MIDTRANS_SERVER_KEY', ''):
                with patch.object(settings, 'DUITKU_MERCHANT_CODE', 'test'):
                    with patch.object(settings, 'DUITKU_API_KEY', 'test'):
                        result = await reconcile_pending_duitku_payments()

        assert result == 0