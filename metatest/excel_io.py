"""엑셀(.xlsx) 입출력.

시트 구조는 Claude 시트에서 내려받은 파일과 같다. 열은 위치가 아니라 머리글 이름으로 찾으므로
사용자가 열 순서를 바꾸거나 열을 추가해도 동작한다.
수식을 지키기 위해 값 읽기용(data_only)과 쓰기용 두 벌로 연다.
"""
import datetime as dt
import os
import shutil

import openpyxl

SHEET_CASES = "테스트케이스"
SHEET_DEFECTS = "결함관리대장"
SHEET_PERF = "성능테스트"
SHEET_DR = "장애복구테스트"
SHEET_IFS = "인터페이스목록"


class Table:
    """한 시트 안의 표: 머리글 행과 열 위치."""

    def __init__(self, ws, ws_val, header_row, cols):
        self.ws, self.ws_val, self.header_row, self.cols = ws, ws_val, header_row, cols

    def col(self, name, required=True):
        c = self.cols.get(name)
        if c is None and required:
            raise KeyError(f"'{self.ws.title}' 시트에 '{name}' 열이 없습니다")
        return c

    def has(self, name):
        return name in self.cols

    def ensure_col(self, name):
        """열이 없으면 표 오른쪽 끝에 머리글을 추가한다."""
        if name not in self.cols:
            c = max(self.cols.values()) + 1
            self.ws.cell(self.header_row, c, name)
            self.cols[name] = c
        return self.cols[name]

    def rows(self):
        """첫 열이 빈 행을 만날 때까지의 데이터 행 번호."""
        r = self.header_row + 1
        first = min(self.cols.values())
        while True:
            v = self.ws_val.cell(r, first).value
            if v is None or str(v).strip() == "":
                return
            yield r
            r += 1

    def last_row(self):
        last = self.header_row
        for r in self.rows():
            last = r
        return last

    def get(self, r, name, default=None):
        c = self.cols.get(name)
        if c is None:
            return default
        v = self.ws_val.cell(r, c).value
        return default if v is None else v

    def set(self, r, name, value):
        c = self.ensure_col(name)
        cell = self.ws.cell(r, c, value)
        if isinstance(value, (dt.date, dt.datetime)):
            cell.number_format = "yyyy-mm-dd"
        self.ws_val.cell(r, c, value)


class Book:
    """테스트 문서. path가 .xlsx면 openpyxl(또는 --excel-com), 폴더면 CSV 모음으로 연다."""

    def __init__(self, path, com=False):
        from . import backends as B
        self.path, self.kind = path, "xlsx"
        self._backed_up = False
        if os.path.isdir(path):
            self.kind = "csv"
            self.wb = self.wb_val = B.CsvWorkbook(path)
        elif com:
            self.kind = "com"
            self.wb = self.wb_val = B.ComWorkbook(path)
        else:
            reason = B.diagnose(path)
            if reason:
                raise B.DrmError(reason + "\n" + B.DRM_HELP)
            try:
                self.wb = openpyxl.load_workbook(path)
                self.wb_val = openpyxl.load_workbook(path, data_only=True)
            except Exception as e:
                raise B.DrmError(f"엑셀을 읽지 못했습니다: {type(e).__name__}: {e}\n" + B.DRM_HELP)

    def has_sheet(self, name):
        return name in self.wb.sheetnames

    def table(self, sheet, first_header, scan_rows=40):
        ws, wsv = self.wb[sheet], self.wb_val[sheet]
        for r in range(1, scan_rows + 1):
            for c in range(1, min(ws.max_column, 40) + 1):
                if str(wsv.cell(r, c).value or "").strip() == first_header:
                    cols = {}
                    cc = c
                    while True:
                        h = wsv.cell(r, cc).value
                        if h is None or str(h).strip() == "":
                            break
                        cols[str(h).strip()] = cc
                        cc += 1
                    return Table(ws, wsv, r, cols)
        raise KeyError(f"'{sheet}' 시트에서 머리글 '{first_header}'을 찾지 못했습니다")

    def inputs(self, sheet, until_row):
        """표 위쪽의 '라벨 | 값' 입력 칸을 사전으로 읽는다."""
        wsv = self.wb_val[sheet]
        out = {}
        for r in range(1, until_row):
            k, v = wsv.cell(r, 1).value, wsv.cell(r, 2).value
            if k is not None and v is not None:
                out[str(k).strip()] = v
        return out

    def save(self, out_path=None, backup=True):
        out_path = out_path or self.path
        if self.kind == "csv":
            if backup and not self._backed_up and out_path == self.path:
                stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
                shutil.copytree(self.path, f"{self.path.rstrip(os.sep)}_백업_{stamp}")
            self._backed_up = True
            self.wb.save(out_path)
            return out_path
        if self.kind == "com":
            self.wb.save(None if out_path == self.path else out_path)
            return out_path
        if backup and not self._backed_up and os.path.exists(out_path):
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            shutil.copy2(out_path, f"{os.path.splitext(out_path)[0]}_백업_{stamp}.xlsx")
        self._backed_up = True
        self.wb.save(out_path)
        return out_path

    def close(self):
        if self.kind == "com":
            self.wb.close()


def export_csv(xlsx, folder):
    """읽을 수 있는 .xlsx를 시트별 CSV(계산된 값)로 내보낸다."""
    from .backends import _fmt
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    os.makedirs(folder, exist_ok=True)
    import csv
    for ws in wb.worksheets:
        with open(os.path.join(folder, ws.title + ".csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            for row in ws.iter_rows(values_only=True):
                w.writerow([_fmt(v) for v in row])
    return wb.sheetnames


def import_csv(folder, xlsx, out=None):
    """CSV 폴더의 값을 .xlsx에 합친다. 수식이 있는 칸은 건드리지 않는다."""
    from .backends import CsvWorkbook
    src = CsvWorkbook(folder)
    wb = openpyxl.load_workbook(xlsx)
    changed = 0
    for name in src.sheetnames:
        if name not in wb.sheetnames:
            continue
        ws, s = wb[name], src[name]
        for (r, c), v in s.grid.items():
            cell = ws.cell(r, c)
            if isinstance(cell.value, str) and cell.value.startswith("="):
                continue
            if cell.value != v and not (cell.value is not None and str(cell.value) == str(v)):
                cell.value = v
                changed += 1
    wb.save(out or xlsx)
    return changed


def find_input(inputs, *keywords, default=None):
    """라벨에 키워드가 모두 들어 있는 입력값을 찾는다."""
    for k, v in inputs.items():
        if all(w in k for w in keywords):
            return v
    return default


def today():
    return dt.date.today()
