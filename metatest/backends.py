"""엑셀을 여는 방법 3가지 (DRM 대응).

1. openpyxl  : 일반 .xlsx (기본)
2. CSV 폴더  : DRM 때문에 .xlsx를 직접 못 읽을 때. 시트마다 '<시트명>.csv' 파일 (UTF-8)
3. Excel COM : Windows + 사내 DRM 클라이언트 환경. 실제 Excel로 파일을 열어(DRM이 복호화)
               셀을 직접 읽고 쓰고, 같은 파일로 저장한다(DRM이 다시 암호화). pywin32 필요.

세 방법 모두 openpyxl과 같은 모양(wb[시트].cell(r, c[, value]).value)을 흉내 내므로
나머지 코드는 어느 방법으로 열었는지 몰라도 된다.
"""
import csv
import datetime as dt
import os
import zipfile

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class DrmError(RuntimeError):
    pass


def diagnose(path):
    """openpyxl이 못 여는 이유를 사람이 읽을 문장으로 돌려준다."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError as e:
        return f"파일을 열 수 없습니다: {e}"
    if head[:2] == b"PK" and zipfile.is_zipfile(path):
        return None  # 정상 xlsx 구조
    if head == OLE_MAGIC:
        return ("암호화된 Office 파일입니다 (DRM 또는 열기 암호). "
                "일반 .xlsx처럼 직접 읽을 수 없습니다.")
    return ("엑셀(.xlsx) 형식이 아닙니다. 사내 DRM으로 감싸진 파일일 가능성이 큽니다 "
            f"(파일 앞부분: {head.hex()}).")


DRM_HELP = """
DRM이 걸린 파일은 다음 중 하나로 실행하세요.
  1) Windows에서 Excel로 직접 열어 처리 (DRM 클라이언트가 복호화):   --excel-com
     pip install pywin32 필요. 실행 중 Excel 창이 열리며, 결과는 같은 파일에 저장됩니다.
  2) CSV로 내보내 처리:   python -m metatest export-csv -x 파일.xlsx --csv-dir 폴더   (DRM 해제 PC에서)
     또는 Excel에서 시트별로 'CSV UTF-8'로 저장해 한 폴더에 두고   -x 폴더경로
     처리 후 import-csv 명령으로 결과를 엑셀에 다시 합칩니다.
  3) 보안 담당자에게 테스트 문서의 DRM 예외(평문 반출) 승인을 받는 방법도 있습니다.
"""


# ---------------------------------------------------------------- 공통 셀 객체
class _Cell:
    def __init__(self, sheet, r, c):
        self._s, self.row, self.column = sheet, r, c

    @property
    def value(self):
        return self._s._get(self.row, self.column)

    @value.setter
    def value(self, v):
        self._s._set(self.row, self.column, v)

    @property
    def number_format(self):
        return self._s._get_fmt(self.row, self.column)

    @number_format.setter
    def number_format(self, f):
        self._s._set_fmt(self.row, self.column, f)


class _SheetBase:
    def cell(self, row, column, value=None):
        c = _Cell(self, row, column)
        if value is not None:
            c.value = value
        return c

    def _get_fmt(self, r, c):
        return None

    def _set_fmt(self, r, c, f):
        pass


# ---------------------------------------------------------------- CSV 폴더
class CsvSheet(_SheetBase):
    def __init__(self, title, path):
        self.title, self.path = title, path
        self.grid = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig", newline="") as f:
                for r, row in enumerate(csv.reader(f), 1):
                    for c, v in enumerate(row, 1):
                        if v != "":
                            self.grid[(r, c)] = _parse(v)

    @property
    def max_column(self):
        return max((c for _, c in self.grid), default=1)

    @property
    def max_row(self):
        return max((r for r, _ in self.grid), default=1)

    def _get(self, r, c):
        return self.grid.get((r, c))

    def _set(self, r, c, v):
        if v is None:
            self.grid.pop((r, c), None)
        else:
            self.grid[(r, c)] = v

    def save(self, path=None):
        rows = []
        for r in range(1, self.max_row + 1):
            rows.append([_fmt(self.grid.get((r, c))) for c in range(1, self.max_column + 1)])
        with open(path or self.path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)


def _parse(v):
    s = v.strip()
    try:
        if s.lstrip("-").isdigit() and not (len(s) > 1 and s.startswith("0")):
            return int(s)
        if s.replace(".", "", 1).lstrip("-").isdigit() and s.count(".") == 1:
            return float(s)
    except ValueError:
        pass
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            return dt.datetime.strptime(s, "%Y-%m-%d")
        except ValueError:
            pass
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100
        except ValueError:
            pass
    return v


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%Y-%m-%d")
    return str(v)


class CsvWorkbook:
    """폴더 안의 '<시트명>.csv' 파일들을 하나의 통합문서처럼 다룬다."""

    def __init__(self, folder):
        self.folder = folder
        self.sheets = {}
        for fn in sorted(os.listdir(folder)):
            if fn.lower().endswith(".csv"):
                name = os.path.splitext(fn)[0]
                self.sheets[name] = CsvSheet(name, os.path.join(folder, fn))
        if not self.sheets:
            raise FileNotFoundError(f"'{folder}'에 CSV 파일이 없습니다 (시트명.csv)")

    @property
    def sheetnames(self):
        return list(self.sheets)

    def __getitem__(self, name):
        return self.sheets[name]

    def save(self, out=None):
        folder = out or self.folder
        os.makedirs(folder, exist_ok=True)
        for name, s in self.sheets.items():
            s.save(os.path.join(folder, name + ".csv"))


# ---------------------------------------------------------------- Excel COM (Windows)
class ComSheet(_SheetBase):
    def __init__(self, ws):
        self.ws, self.title = ws, ws.Name
        self._cache = {}

    @property
    def max_column(self):
        ur = self.ws.UsedRange
        return ur.Column + ur.Columns.Count - 1

    def _get(self, r, c):
        if (r, c) in self._cache:
            return self._cache[(r, c)]
        v = self.ws.Cells(r, c).Value
        if hasattr(v, "year") and hasattr(v, "hour"):   # pywintypes 날짜
            v = dt.datetime(v.year, v.month, v.day, v.hour, v.minute, v.second)
        return v

    def _set(self, r, c, v):
        self._cache[(r, c)] = v
        if isinstance(v, dt.datetime):
            pass
        elif isinstance(v, dt.date):
            v = dt.datetime(v.year, v.month, v.day)
        self.ws.Cells(r, c).Value = "" if v is None else v

    def _get_fmt(self, r, c):
        return self.ws.Cells(r, c).NumberFormat

    def _set_fmt(self, r, c, f):
        self.ws.Cells(r, c).NumberFormat = f


class ComWorkbook:
    def __init__(self, path, visible=True):
        try:
            import win32com.client  # pywin32
        except ImportError:
            raise DrmError("--excel-com은 Windows에서 pywin32가 있어야 합니다:  pip install pywin32")
        self.app = win32com.client.DispatchEx("Excel.Application")
        self.app.Visible = visible
        self.app.DisplayAlerts = False
        self.wb = self.app.Workbooks.Open(os.path.abspath(path))
        self.app.Calculation = -4105   # 자동 계산
        self._sheets = {self.wb.Worksheets(i).Name: ComSheet(self.wb.Worksheets(i))
                        for i in range(1, self.wb.Worksheets.Count + 1)}

    @property
    def sheetnames(self):
        return list(self._sheets)

    def __getitem__(self, name):
        return self._sheets[name]

    def save(self, out=None):
        if out and os.path.abspath(out) != os.path.abspath(self.wb.FullName):
            self.wb.SaveCopyAs(os.path.abspath(out))
        else:
            self.wb.Save()

    def close(self):
        try:
            self.wb.Close(SaveChanges=False)
        finally:
            self.app.Quit()
