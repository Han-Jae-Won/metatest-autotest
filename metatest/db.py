"""테스트 DB (SQLite 파일 하나).

인터페이스목록·테스트케이스·결함관리대장·성능테스트·장애복구테스트를 표로 보관하고, 기준값(목표 TPS 등),
테스트 대상 서버 목록, 실행 이력도 함께 둔다. 엑셀은 가져오기·내보내기용 부가 기능이다.

자동화 모듈(generate·functional·performance·failover·export-load)은 엑셀과 같은 Book/Table 인터페이스로
이 DB를 읽고 쓰므로, 엑셀에서 하던 자동 테스트를 DB에서 그대로 할 수 있다.

표의 열 이름은 엑셀 머리글과 같다(한글). 열은 필요하면 자동으로 늘어난다.
"""
import datetime as dt
import json
import os
import re
import shutil
import sqlite3

SHEET_IFS, SHEET_CASES, SHEET_DEFECTS, SHEET_PERF, SHEET_DR = "인터페이스목록", "테스트케이스", "결함관리대장", "성능테스트", "장애복구테스트"

# 시트별: (키 열, 기본 열 목록, 자동 계산 열)
SHEETS = {
    SHEET_IFS: ("인터페이스 ID", ["인터페이스 ID", "인터페이스명", "구분", "대상 기관·시스템", "연계 방식", "메타 등록", "확인 상태",
                              "케이스 수", "성공 수", "커버리지"], ["케이스 수", "성공 수", "커버리지"]),
    SHEET_CASES: ("TC ID", ["TC ID", "테스트 단계", "구분", "인터페이스 ID", "대상(기관·시스템)", "시나리오 유형", "테스트 내용", "기대 결과",
                            "요청 데이터", "기대 응답코드", "수행 결과", "실제 결과", "결함 ID", "수행자", "수행일"], []),
    SHEET_DEFECTS: ("결함 ID", ["결함 ID", "TC ID", "등급", "상태", "원인 구분", "결함 내용", "재현 절차·로그", "등록자", "등록일",
                               "담당 개발자", "원인·조치 내용", "조치일", "재검증 결과", "재검증일"], []),
    SHEET_PERF: ("시나리오 ID", ["시나리오 ID", "유형", "대상", "부하 수준 (목표 대비)", "부하 TPS", "지속 시간·방법", "확인 내용", "측정 TPS",
                               "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대", "판정", "관찰 내용·병목"], ["부하 TPS", "판정"]),
    SHEET_DR: ("시나리오 ID", ["시나리오 ID", "장애 유형", "대상", "장애 유발 방법", "장애 중 기대 동작", "복구 후 기대 결과", "장애 시점 거래 수",
                             "상태 확정 건수", "상태 불명 건수", "중복 처리 건수", "유실 건수", "절체·복구 시간 (초)", "대사 기준 (로그·DB)",
                             "대사 결과", "판정", "관찰 내용"], ["판정"]),
}
SHEET_ORDER = [SHEET_IFS, SHEET_CASES, SHEET_DEFECTS, SHEET_PERF, SHEET_DR]

# 시트 위쪽 '기준값' 칸 (엑셀 A열 라벨 | B열 값)
DEFAULT_SETTINGS = {
    SHEET_PERF: [("목표 TPS (피크)", 200), ("평균 응답시간 기준 (ms)", 300), ("95% 응답시간 기준 (ms)", 1000),
                 ("허용 오류율", 0.001), ("CPU 최대 사용률 기준", 0.7)],
    SHEET_DR: [("허용 절체·복구 시간 (초)", 30), ("장애 유발 시 부하 조건", "목표 TPS의 50% 유지")],
}

SERVER_KINDS = ["샘플 서버 (로컬 jar)", "샘플 서버 (도커)", "파이썬 모의 서버", "외부 서버 (직접 기동)"]
SERVER_COLS = ["이름", "종류", "호스트", "FEP 포트", "관리 포트", "HTTP 포트", "기관 포트", "기관 관리 포트", "설정 파일", "메모"]
DEFAULT_PORTS = {"FEP 포트": 9100, "관리 포트": 9101, "HTTP 포트": 9102, "기관 포트": 9200, "기관 관리 포트": 9201}
DEFAULT_SERVERS = [
    {"이름": "샘플 서버 (내 PC)", "종류": SERVER_KINDS[0], "설정 파일": "config.sample-server.yaml",
     "메모": "연습용 Spring Boot 서버를 이 PC에서 java로 띄움 (Java 21 필요)"},
    {"이름": "샘플 서버 (도커)", "종류": SERVER_KINDS[1], "설정 파일": "config.sample-server.yaml",
     "메모": "같은 샘플 서버를 Docker Desktop으로 띄움"},
    {"이름": "파이썬 모의 서버", "종류": SERVER_KINDS[2], "설정 파일": "config.example.yaml", "기관 포트": None, "기관 관리 포트": None,
     "메모": "설치 없이 바로 되는 가장 단순한 모의 서버"},
]


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


def _plain(v):
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") if (v.hour or v.minute or v.second) else v.strftime("%Y-%m-%d")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)
    if isinstance(v, str) and v.strip() == "":
        return None
    return v


def num(v, default=None):
    try:
        if v is None or str(v).strip() == "":
            return default
        s = str(v).strip().rstrip("%")
        f = float(s.replace(",", ""))
        return f / 100 if str(v).strip().endswith("%") else f
    except ValueError:
        return default


class TestDB:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        new = not os.path.exists(self.path)
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.con = sqlite3.connect(self.path, timeout=15)
        self.con.execute("PRAGMA journal_mode=WAL")
        self._schema()
        if new:
            self.seed_defaults()

    # ------------------------------------------------------------ 구조
    def _schema(self):
        c = self.con
        c.execute("CREATE TABLE IF NOT EXISTS _settings (시트 TEXT, 항목 TEXT, 값, 순서 INTEGER, PRIMARY KEY (시트, 항목))")
        c.execute("CREATE TABLE IF NOT EXISTS _servers (_row INTEGER PRIMARY KEY, " + ", ".join(f"{q(x)}" for x in SERVER_COLS) + ")")
        c.execute("CREATE TABLE IF NOT EXISTS _runs (_row INTEGER PRIMARY KEY, 시작 TEXT, 종료 TEXT, 작업 TEXT, 대상 서버 TEXT, "
                  "결과 TEXT, 요약 TEXT, 보고서 TEXT)".replace("대상 서버", q("대상 서버")))
        c.execute("CREATE TABLE IF NOT EXISTS _meta (k TEXT PRIMARY KEY, v)")
        for sheet, (_, cols, _) in SHEETS.items():
            c.execute(f"CREATE TABLE IF NOT EXISTS {q(sheet)} (_row INTEGER PRIMARY KEY, " + ", ".join(q(x) for x in cols) + ")")
        c.commit()

    def seed_defaults(self):
        for sheet, items in DEFAULT_SETTINGS.items():
            for i, (k, v) in enumerate(items):
                self.con.execute("INSERT OR IGNORE INTO _settings VALUES (?,?,?,?)", (sheet, k, v, i))
        if not self.con.execute("SELECT COUNT(*) FROM _servers").fetchone()[0]:
            for s in DEFAULT_SERVERS:
                self.save_server(None, {**{"호스트": "127.0.0.1"}, **DEFAULT_PORTS, **s})
        self.con.commit()

    def columns(self, sheet):
        return [r[1] for r in self.con.execute(f"PRAGMA table_info({q(sheet)})") if r[1] != "_row"]

    def add_column(self, sheet, name):
        if name not in self.columns(sheet):
            self.con.execute(f"ALTER TABLE {q(sheet)} ADD COLUMN {q(name)}")

    def sheets(self):
        return list(SHEET_ORDER)

    # ------------------------------------------------------------ 행
    def rows(self, sheet, where=""):
        cols = self.columns(sheet)
        cur = self.con.execute(f"SELECT _row, {', '.join(q(c) for c in cols)} FROM {q(sheet)} {where} ORDER BY _row")
        return cols, [dict(zip(["_row"] + cols, r)) for r in cur]

    def get_row(self, sheet, rowid):
        cols = self.columns(sheet)
        r = self.con.execute(f"SELECT {', '.join(q(c) for c in cols)} FROM {q(sheet)} WHERE _row=?", (rowid,)).fetchone()
        return dict(zip(cols, r)) if r else None

    def save_row(self, sheet, rowid, values, commit=True):
        """rowid가 None이면 새 행. 반환: rowid"""
        values = {k: _plain(v) for k, v in values.items() if k != "_row"}
        for k in values:
            self.add_column(sheet, k)
        if rowid is None or not self.con.execute(f"SELECT 1 FROM {q(sheet)} WHERE _row=?", (rowid,)).fetchone():
            cols = list(values)
            cur = self.con.execute(f"INSERT INTO {q(sheet)} (_row{''.join(', ' + q(c) for c in cols)}) VALUES (?{', ?' * len(cols)})",
                                   [rowid] + [values[c] for c in cols])
            rowid = cur.lastrowid
        elif values:
            self.con.execute(f"UPDATE {q(sheet)} SET {', '.join(q(c) + '=?' for c in values)} WHERE _row=?",
                             list(values.values()) + [rowid])
        if commit:
            self.con.commit()
        return rowid

    def delete_rows(self, sheet, rowids):
        self.con.executemany(f"DELETE FROM {q(sheet)} WHERE _row=?", [(r,) for r in rowids])
        self.con.commit()

    def key_exists(self, sheet, key_value, exclude_row=None):
        key = SHEETS[sheet][0]
        r = self.con.execute(f"SELECT _row FROM {q(sheet)} WHERE {q(key)}=? AND _row IS NOT ?", (key_value, exclude_row)).fetchone()
        return r is not None

    def count(self, sheet, where="", args=()):
        return self.con.execute(f"SELECT COUNT(*) FROM {q(sheet)} {where}", args).fetchone()[0]

    # ------------------------------------------------------------ 기준값
    def settings(self, sheet):
        return [(k, v) for k, v in self.con.execute("SELECT 항목, 값 FROM _settings WHERE 시트=? ORDER BY 순서, 항목", (sheet,))]

    def set_setting(self, sheet, key, value, order=None):
        if order is None:
            order = self.con.execute("SELECT COALESCE(MAX(순서), -1) + 1 FROM _settings WHERE 시트=?", (sheet,)).fetchone()[0]
            old = self.con.execute("SELECT 순서 FROM _settings WHERE 시트=? AND 항목=?", (sheet, key)).fetchone()
            order = old[0] if old else order
        self.con.execute("INSERT OR REPLACE INTO _settings VALUES (?,?,?,?)", (sheet, key, _plain(value), order))
        self.con.commit()

    def setting(self, sheet, *keywords, default=None):
        for k, v in self.settings(sheet):
            if all(w in k for w in keywords):
                return v
        return default

    # ------------------------------------------------------------ 서버
    def servers(self):
        cur = self.con.execute(f"SELECT _row, {', '.join(q(c) for c in SERVER_COLS)} FROM _servers ORDER BY _row")
        return [dict(zip(["_row"] + SERVER_COLS, r)) for r in cur]

    def server(self, name):
        return next((s for s in self.servers() if s["이름"] == name), None)

    def save_server(self, rowid, s):
        vals = [_plain(s.get(c)) for c in SERVER_COLS]
        if rowid is None:
            rowid = self.con.execute(f"INSERT INTO _servers ({', '.join(q(c) for c in SERVER_COLS)}) VALUES ({', '.join('?' * len(SERVER_COLS))})",
                                     vals).lastrowid
        else:
            self.con.execute(f"UPDATE _servers SET {', '.join(q(c) + '=?' for c in SERVER_COLS)} WHERE _row=?", vals + [rowid])
        self.con.commit()
        return rowid

    def delete_server(self, rowid):
        self.con.execute("DELETE FROM _servers WHERE _row=?", (rowid,))
        self.con.commit()

    # ------------------------------------------------------------ 실행 이력
    def add_run(self, job, server, started):
        rid = self.con.execute(f"INSERT INTO _runs (시작, 작업, {q('대상 서버')}, 결과) VALUES (?,?,?,?)",
                               (started, job, server, "실행 중")).lastrowid
        self.con.commit()
        return rid

    def finish_run(self, rid, result, summary, report=None):
        self.con.execute("UPDATE _runs SET 종료=?, 결과=?, 요약=?, 보고서=? WHERE _row=?",
                         (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), result,
                          json.dumps(summary, ensure_ascii=False, default=str), report, rid))
        self.con.commit()

    def runs(self, limit=50):
        cur = self.con.execute(f"SELECT _row, 시작, 종료, 작업, {q('대상 서버')}, 결과, 요약, 보고서 FROM _runs ORDER BY _row DESC LIMIT ?", (limit,))
        return [dict(zip(["_row", "시작", "종료", "작업", "대상 서버", "결과", "요약", "보고서"], r)) for r in cur]

    def meta(self, k, default=None):
        r = self.con.execute("SELECT v FROM _meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_meta(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO _meta VALUES (?,?)", (k, v))
        self.con.commit()

    # ------------------------------------------------------------ 현황
    def summary(self):
        """전역 상태 표시용 숫자들."""
        s = {}
        s["인터페이스"] = self.count(SHEET_IFS, f"WHERE COALESCE({q('인터페이스 ID')},'') NOT IN ('') AND {q('인터페이스 ID')} NOT LIKE '[%'")
        s["케이스"] = self.count(SHEET_CASES, f"WHERE COALESCE({q('TC ID')},'')<>''")
        for k in ("성공", "실패"):
            s[k] = self.count(SHEET_CASES, f"WHERE {q('수행 결과')}=?", (k,))
        s["미수행"] = s["케이스"] - s["성공"] - s["실패"]
        s["열린 결함"] = self.count(SHEET_DEFECTS, f"WHERE COALESCE({q('결함 ID')},'')<>'' AND COALESCE(상태,'') NOT IN ('종료', '취소')")
        s["결함"] = self.count(SHEET_DEFECTS, f"WHERE COALESCE({q('결함 ID')},'')<>''")
        for sheet, name in ((SHEET_PERF, "성능"), (SHEET_DR, "장애복구")):
            s[name + " 적합"] = self.count(sheet, "WHERE 판정='적합'")
            s[name + " 부적합"] = self.count(sheet, "WHERE 판정='부적합'")
            s[name] = self.count(sheet, f"WHERE COALESCE({q('시나리오 ID')},'')<>''")
        return s

    def refresh_derived(self):
        """엑셀에서는 수식이던 칸(판정·커버리지 등)을 다시 계산한다."""
        c = self.con
        # 인터페이스별 케이스 수·성공 수·커버리지
        stats = {}
        for iid, res in c.execute(f"SELECT {q('인터페이스 ID')}, {q('수행 결과')} FROM {q(SHEET_CASES)}"):
            a = stats.setdefault(str(iid), [0, 0])
            a[0] += 1
            a[1] += res == "성공"
        for rowid, iid in c.execute(f"SELECT _row, {q('인터페이스 ID')} FROM {q(SHEET_IFS)}").fetchall():
            n, ok = stats.get(str(iid), [0, 0])
            c.execute(f"UPDATE {q(SHEET_IFS)} SET {q('케이스 수')}=?, {q('성공 수')}=?, 커버리지=? WHERE _row=?",
                      (n, ok, round(ok / n, 3) if n else None, rowid))
        # 성능 판정
        target = num(self.setting(SHEET_PERF, "목표", "TPS"), 0)
        lim = [num(self.setting(SHEET_PERF, *k)) for k in (("평균",), ("95%",), ("오류율",), ("CPU",))]
        for row in self.rows(SHEET_PERF)[1]:
            meas = [num(row.get(k)) for k in ("측정 TPS", "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대")]
            level = num(row.get("부하 수준 (목표 대비)"))
            if all(m is None for m in meas):
                verdict = "미측정"
            else:
                ok = all(m is None or l is None or m <= l for m, l in zip(meas[1:], lim))
                verdict = "적합" if ok else "부적합"
            c.execute(f"UPDATE {q(SHEET_PERF)} SET 판정=?, {q('부하 TPS')}=? WHERE _row=?",
                      (verdict, round(target * level, 1) if level is not None and target else row.get("부하 TPS"), row["_row"]))
        # 장애복구 판정
        allow = num(self.setting(SHEET_DR, "허용", "시간"), 30)
        for row in self.rows(SHEET_DR)[1]:
            g, h, i, j, k, l = (num(row.get(x)) for x in ("장애 시점 거래 수", "상태 확정 건수", "상태 불명 건수", "중복 처리 건수",
                                                         "유실 건수", "절체·복구 시간 (초)"))
            if all(x is None for x in (g, h, i, j, k, l)):
                verdict = "미측정"
            else:
                ok = h == g and not i and not j and not k and (l or 0) <= allow and row.get("대사 결과") == "일치"
                verdict = "적합" if ok else "부적합"
            c.execute(f"UPDATE {q(SHEET_DR)} SET 판정=? WHERE _row=?", (verdict, row["_row"]))
        c.commit()

    def backup(self):
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = os.path.splitext(self.path)[0] + f"_백업_{stamp}.db"
        self.con.commit()
        b = sqlite3.connect(dst)
        self.con.backup(b)
        b.close()
        return dst

    def close(self):
        self.con.commit()
        self.con.close()

    # ------------------------------------------------------------ 엑셀
    def import_excel(self, xlsx, replace=True, log=print):
        """엑셀(.xlsx 또는 CSV 폴더)의 5개 시트를 DB로 가져온다. replace=True면 기존 행을 지운다."""
        from .excel_io import Book
        book = Book(xlsx)
        done = {}
        try:
            for sheet in SHEET_ORDER:
                if not book.has_sheet(sheet):
                    continue
                key = SHEETS[sheet][0]
                try:
                    t = book.table(sheet, key)
                except KeyError as e:
                    log(f"  {sheet}: 건너뜀 ({e})")
                    continue
                if replace:
                    self.con.execute(f"DELETE FROM {q(sheet)}")
                n = 0
                for r in t.rows():
                    vals = {h: t.get(r, h) for h in t.cols}
                    if not str(vals.get(key) or "").strip():
                        continue
                    if not replace:
                        old = self.con.execute(f"SELECT _row FROM {q(sheet)} WHERE {q(key)}=?", (str(vals[key]),)).fetchone()
                        self.save_row(sheet, old[0] if old else None, vals, commit=False)
                    else:
                        self.save_row(sheet, None, vals, commit=False)
                    n += 1
                for k, v in book.inputs(sheet, t.header_row).items():
                    if v is not None and not str(k).endswith(("시나리오", "기준 (예시값, 고객사 협의 후 수정)")):
                        self.set_setting(sheet, k, v)
                done[sheet] = n
                log(f"  {sheet}: {n}행")
        finally:
            book.close()
        self.con.commit()
        self.refresh_derived()
        return done

    def export_excel(self, xlsx):
        """DB 내용을 새 엑셀 파일로 내보낸다 (시트 5개 + 요약 + 실행이력)."""
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        self.refresh_derived()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "요약"
        head = Font(bold=True, color="FFFFFF")
        fill = PatternFill("solid", fgColor="1565C0")
        ws.append(["항목", "값"])
        for k, v in self.summary().items():
            ws.append([k, v])
        ws.append(["내보낸 시각", dt.datetime.now().strftime("%Y-%m-%d %H:%M")])
        for sheet in SHEET_ORDER:
            w = wb.create_sheet(sheet)
            st = self.settings(sheet)
            for k, v in st:
                w.append([k, v])
            if st:
                w.append([])
            cols, rows = self.rows(sheet)
            w.append(cols)
            hr = w.max_row
            for c in range(1, len(cols) + 1):
                w.cell(hr, c).font, w.cell(hr, c).fill = head, fill
            for r in rows:
                w.append([r[c] for c in cols])
            for i, c in enumerate(cols, 1):
                width = max([len(str(c))] + [min(len(str(r[c] or "")), 50) for r in rows[:200]]) + 2
                w.column_dimensions[openpyxl.utils.get_column_letter(i)].width = min(width * 1.3, 60)
            w.freeze_panes = w.cell(hr + 1, 1)
        w = wb.create_sheet("실행이력")
        w.append(["시작", "종료", "작업", "대상 서버", "결과", "요약"])
        for r in self.runs(500):
            w.append([r["시작"], r["종료"], r["작업"], r["대상 서버"], r["결과"], r["요약"]])
        for wsx in wb.worksheets:
            for row in wsx.iter_rows():
                for cell in row:
                    cell.alignment = Alignment(vertical="top", wrap_text=False)
        if os.path.exists(xlsx):
            shutil.copy2(xlsx, os.path.splitext(xlsx)[0] + f"_백업_{dt.datetime.now():%Y%m%d_%H%M%S}.xlsx")
        wb.save(xlsx)
        return xlsx


# ====================================================================== 자동화 모듈용 Book/Table
class DbTable:
    """excel_io.Table과 같은 모양. 행 번호 = DB의 _row."""

    def __init__(self, db, sheet):
        self.db, self.sheet = db, sheet
        self.key = SHEETS.get(sheet, (None,))[0]
        self.header_row = 0
        self._load()

    def _load(self):
        cols = self.db.columns(self.sheet)
        self.cols = {c: i + 1 for i, c in enumerate(cols)}
        self.data = {r["_row"]: r for r in self.db.rows(self.sheet)[1]}

    def col(self, name, required=True):
        c = self.cols.get(name)
        if c is None and required:
            raise KeyError(f"'{self.sheet}' 표에 '{name}' 열이 없습니다")
        return c

    def has(self, name):
        return name in self.cols

    def ensure_col(self, name):
        if name not in self.cols:
            self.db.add_column(self.sheet, name)
            self.cols[name] = len(self.cols) + 1
        return self.cols[name]

    def rows(self):
        for r in sorted(self.data):
            if str(self.data[r].get(self.key) or "").strip():
                yield r

    def last_row(self):
        return max(self.data, default=0)

    def get(self, r, name, default=None):
        v = self.data.get(r, {}).get(name)
        return default if v is None else v

    def set(self, r, name, value):
        self.ensure_col(name)
        value = _plain(value)
        self.db.save_row(self.sheet, r, {name: value}, commit=False)
        self.data.setdefault(r, {"_row": r})[name] = value


class DbBook:
    kind = "db"

    def __init__(self, path):
        self.path = path
        self.db = TestDB(path)

    def has_sheet(self, name):
        return name in SHEETS

    def table(self, sheet, first_header=None):
        return DbTable(self.db, sheet)

    def inputs(self, sheet, until_row=None):
        return dict(self.db.settings(sheet))

    def save(self, out_path=None, backup=True):
        self.db.con.commit()
        self.db.refresh_derived()
        return self.path

    def close(self):
        self.db.close()


def is_db_path(p):
    return bool(p) and str(p).lower().endswith((".db", ".sqlite", ".sqlite3"))


# ====================================================================== 서버 대상 바꾸기
def apply_server(cfg, srv):
    """설정 파일 안의 127.0.0.1/localhost와 기본 포트(9100·9101·9102·9200·9201)를 등록된 서버 값으로 바꾼다."""
    if not srv:
        return cfg
    host = str(srv.get("호스트") or "127.0.0.1").strip()
    pmap = {}
    for k, d in DEFAULT_PORTS.items():
        v = srv.get(k)
        if v not in (None, ""):
            pmap[d] = int(num(v, d))
    hosts = ("127.0.0.1", "localhost")

    def fix_str(s):
        def rep(m):
            p = int(m.group(2))
            return f"{host}:{pmap.get(p, p)}"
        return re.sub(r"(127\.0\.0\.1|localhost):(\d+)", rep, s)

    def walk(o):
        if isinstance(o, dict):
            if o.get("host") in hosts:
                o["host"] = host
                if o.get("port") is not None and int(o["port"]) in pmap:
                    o["port"] = pmap[int(o["port"])]
            for k, v in list(o.items()):
                if k.startswith("_"):
                    continue
                o[k] = walk(v)
            return o
        if isinstance(o, list):
            return [walk(x) for x in o]
        if isinstance(o, str):
            return fix_str(o)
        return o
    walk(cfg)
    cfg["_server"] = srv.get("이름")
    return cfg
