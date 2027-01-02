import sys
from pathlib import Path
import openpyxl
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

sys.path.insert(0, "E:/Hermes/skills/productivity/google-workspace/scripts")
class MockPM:
    def sync_venv(self, *a, **k): pass
    def ensure_import(self, name): __import__(name)
sys.modules['pm'] = MockPM()

creds = Credentials.from_authorized_user_file("E:/Hermes/google_token.json")

xlsx_path = Path("E:/Hermes/job-search/applications.xlsx")
wb = openpyxl.load_workbook(xlsx_path)
ws = wb.active

headers = [cell.value for cell in ws[1]]
rows = []
for row_idx in range(2, ws.max_row + 1):
    row_data = {headers[col_idx]: ws.cell(row=row_idx, column=col_idx+1).value for col_idx in range(len(headers))}
    rows.append(row_data)

service = build("sheets", "v4", credentials=creds)
sheet_id = "17jDPQeYQtCoi9OKqXBt5eycZkkm9lgqkrrx2K5Vg6B0"

values = [headers] + [[row.get(h, "") for h in headers] for row in rows]

body = {"values": values}
result = service.spreadsheets().values().update(
    spreadsheetId=sheet_id,
    range="Sheet1!A1",
    valueInputOption="RAW",
    body=body
).execute()
print(f"Written {result.get('updatedRows', 0)} rows x {result.get('updatedColumns', 0)} cols")

sheet_meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
sheet_id_gid = sheet_meta['sheets'][0]['properties']['sheetId']

requests = []
num_rows = len(values)
num_cols = len(headers)

# Header
header_bg = {"red": 0.13, "green": 0.25, "blue": 0.49}
header_fg = {"red": 1.0, "green": 1.0, "blue": 1.0}
requests.append({
    "repeatCell": {
        "range": {"sheetId": sheet_id_gid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": num_cols},
        "cell": {"userEnteredFormat": {"backgroundColor": header_bg, "textFormat": {"bold": True, "foregroundColor": header_fg}, "horizontalAlignment": "CENTER"}},
        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)"
    }
})

# Colors
green_bg = {"red": 0.776, "green": 0.933, "blue": 0.784}
light_blue_bg = {"red": 0.855, "green": 0.933, "blue": 0.953}
orange_bg = {"red": 1.0, "green": 0.9, "blue": 0.6}
red_bg = {"red": 1.0, "green": 0.8, "blue": 0.8}
zebra_bg = {"red": 0.93, "green": 0.96, "blue": 1.0}
white_bg = {"red": 1.0, "green": 1.0, "blue": 1.0}

for i in range(1, num_rows):
    row_idx = i
    bg = zebra_bg if row_idx % 2 == 0 else white_bg
    requests.append({
        "repeatCell": {
            "range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 0, "endColumnIndex": num_cols},
            "cell": {"userEnteredFormat": {"backgroundColor": bg}},
            "fields": "userEnteredFormat.backgroundColor"
        }
    })
    val13 = str(values[row_idx][12] or "").strip()
    if val13 == "Sudah Melamar":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 12, "endColumnIndex": 13}, "cell": {"userEnteredFormat": {"backgroundColor": green_bg, "textFormat": {"bold": True}}}, "fields": "userEnteredFormat(backgroundColor,textFormat)"}
        })
    elif val13 == "Ditolak":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 12, "endColumnIndex": 13}, "cell": {"userEnteredFormat": {"backgroundColor": red_bg, "textFormat": {"bold": True}}}, "fields": "userEnteredFormat(backgroundColor,textFormat)"}
        })
    val14 = str(values[row_idx][13] or "").strip()
    if val14 == "Draft Sent":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 13, "endColumnIndex": 14}, "cell": {"userEnteredFormat": {"backgroundColor": green_bg, "textFormat": {"bold": True}}}, "fields": "userEnteredFormat(backgroundColor,textFormat)"}
        })
    elif val14 == "Draft Created":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 13, "endColumnIndex": 14}, "cell": {"userEnteredFormat": {"backgroundColor": light_blue_bg, "textFormat": {"bold": True}}}, "fields": "userEnteredFormat(backgroundColor,textFormat)"}
        })
    elif val14 == "Failed":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 13, "endColumnIndex": 14}, "cell": {"userEnteredFormat": {"backgroundColor": red_bg, "textFormat": {"bold": True}}}, "fields": "userEnteredFormat(backgroundColor,textFormat)"}
        })
    elif val14 == "Belum Dibuat":
        requests.append({
            "repeatCell": {"range": {"sheetId": sheet_id_gid, "startRowIndex": row_idx, "endRowIndex": row_idx + 1, "startColumnIndex": 13, "endColumnIndex": 14}, "cell": {"userEnteredFormat": {"backgroundColor": orange_bg}}, "fields": "userEnteredFormat.backgroundColor"}
        })

# Freeze + widths
requests.append({"updateSheetProperties": {"properties": {"sheetId": sheet_id_gid, "gridProperties": {"frozenRowCount": 1}}, "fields": "gridProperties.frozenRowCount"}})
col_widths = [12, 30, 35, 40, 8, 20, 50, 30, 14, 30, 12, 50, 16, 18, 22, 18, 30]
for i, w in enumerate(col_widths):
    requests.append({"updateDimensionProperties": {"range": {"sheetId": sheet_id_gid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1}, "properties": {"pixelSize": w}, "fields": "pixelSize"}})

requests.append({"setBasicFilter": {"filter": {"range": {"sheetId": sheet_id_gid, "startRowIndex": 0, "endRowIndex": num_rows, "startColumnIndex": 0, "endColumnIndex": num_cols}}}})

if requests:
    service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": requests}).execute()
    print(f"Formatting applied ({len(requests)} requests)")

print("Google Sheet fully synced!")