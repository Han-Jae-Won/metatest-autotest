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
    SHEET_IFS: ("인터페이스 ID", ["인터페이스 ID", "인터페이스명", "구분", "대상 기관·시스템", "연계 방식", "요청 형식", "응답 형식", "요청 구조", "응답 구조", "반복 항목", "대상 서버", "엔드포인트", "HTTP 메서드",
                              "메타 등록", "확인 상태",
                              "케이스 수", "성공 수", "커버리지"], ["케이스 수", "성공 수", "커버리지"]),
    SHEET_CASES: ("TC ID", ["TC ID", "테스트 단계", "구분", "인터페이스 ID", "대상(기관·시스템)", "시나리오 유형", "테스트 내용", "기대 결과",
                            "요청 데이터", "기대 응답코드", "수행 결과", "실제 결과", "결함 ID", "수행자", "수행일"], []),
    SHEET_DEFECTS: ("결함 ID", ["결함 ID", "TC ID", "등급", "상태", "원인 구분", "결함 내용", "재현 절차·로그", "등록자", "등록일",
                               "담당 개발자", "원인·조치 내용", "조치일", "재검증 결과", "재검증일"], []),
    SHEET_PERF: ("시나리오 ID", ["시나리오 ID", "유형", "대상", "보낼 대상", "보낼 인터페이스 (비율)", "부하 방식", "부하 수준 (목표 대비)", "부하 TPS", "동시 사용자 수",
                               "다 채우는 시간 (초)", "1명당 보낼 횟수", "생각 시간 (ms)", "지속 시간·방법", "확인 내용", "측정 TPS",
                               "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대", "판정", "실행 구분", "관찰 내용·병목"], ["부하 TPS", "판정"]),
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


GROUP_COL = "그룹"
DEFAULT_GROUP = "기본"


def _gw(group, prefix="WHERE"):
    """그룹 조건절. group이 None이면 전체."""
    if group is None:
        return "", ()
    return f"{prefix} COALESCE({q(GROUP_COL)}, '')=?", (group,)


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
        cols = [r[1] for r in c.execute("PRAGMA table_info(_settings)")]
        if cols and GROUP_COL not in cols:           # 예전 DB: 기준값을 그룹별로 옮김
            c.execute("ALTER TABLE _settings RENAME TO _settings_old")
        c.execute(f"CREATE TABLE IF NOT EXISTS _settings ({q(GROUP_COL)} TEXT, 시트 TEXT, 항목 TEXT, 값, 순서 INTEGER, "
                  f"PRIMARY KEY ({q(GROUP_COL)}, 시트, 항목))")
        if cols and GROUP_COL not in cols:
            c.execute("INSERT INTO _settings SELECT '', 시트, 항목, 값, 순서 FROM _settings_old")
            c.execute("DROP TABLE _settings_old")
        c.execute("CREATE TABLE IF NOT EXISTS _servers (_row INTEGER PRIMARY KEY, " + ", ".join(q(x) for x in SERVER_COLS) + ")")
        c.execute(f"CREATE TABLE IF NOT EXISTS _runs (_row INTEGER PRIMARY KEY, 시작 TEXT, 종료 TEXT, 작업 TEXT, {q('대상 서버')} TEXT, "
                  "결과 TEXT, 요약 TEXT, 보고서 TEXT)")
        if GROUP_COL not in [r[1] for r in c.execute("PRAGMA table_info(_runs)")]:
            c.execute(f"ALTER TABLE _runs ADD COLUMN {q(GROUP_COL)} TEXT")
        c.execute("CREATE TABLE IF NOT EXISTS _meta (k TEXT PRIMARY KEY, v)")
        c.execute("CREATE TABLE IF NOT EXISTS _groups (이름 TEXT PRIMARY KEY, 설명 TEXT, 만든날 TEXT, 순서 INTEGER)")
        orphan = 0
        new_formats = False
        for sheet, (_, cols_, _) in SHEETS.items():
            c.execute(f"CREATE TABLE IF NOT EXISTS {q(sheet)} (_row INTEGER PRIMARY KEY, {q(GROUP_COL)}, " + ", ".join(q(x) for x in cols_) + ")")
            have = self.columns(sheet)
            for col in [GROUP_COL] + cols_:            # 새 버전에서 늘어난 열 (예: 요청 형식·응답 형식)
                if col not in have:
                    c.execute(f"ALTER TABLE {q(sheet)} ADD COLUMN {q(col)}")
                    if col in ("응답 형식", "응답 구조"):
                        new_formats = True
            orphan += c.execute(f"UPDATE {q(sheet)} SET {q(GROUP_COL)}=? WHERE COALESCE({q(GROUP_COL)}, '')=''",
                                (DEFAULT_GROUP,)).rowcount
        if orphan:                                    # 그룹 기능 이전 데이터는 '기본' 그룹으로
            self.create_group(DEFAULT_GROUP, "그룹 기능 이전에 만든 데이터", commit=False)
        c.commit()
        if new_formats:                               # 형식 열이 새로 생긴 예전 DB: FEP = 전문, EAI = JSON
            self.fill_formats()
        elif SHEET_IFS in self.sheets():               # 구조 이름 '조합' → '단건+다건'
            for col in ("요청 구조", "응답 구조"):
                c.execute(f"UPDATE {q(SHEET_IFS)} SET {q(col)}='단건+다건' WHERE {q(col)}='조합'")
            c.commit()

    def seed_defaults(self):
        for sheet, items in DEFAULT_SETTINGS.items():
            for i, (k, v) in enumerate(items):
                self.con.execute("INSERT OR IGNORE INTO _settings VALUES ('',?,?,?,?)", (sheet, k, v, i))
        if not self.con.execute("SELECT COUNT(*) FROM _servers").fetchone()[0]:
            for s in DEFAULT_SERVERS:
                self.save_server(None, {**{"호스트": "127.0.0.1"}, **DEFAULT_PORTS, **s})
        self.con.commit()

    def fill_formats(self, group=None):
        """요청·응답 형식이 빈 인터페이스를 채운다: FEP = 전문, 그 밖(EAI 등) = JSON."""
        n = 0
        for col in ("요청 구조", "응답 구조"):          # 예전 이름 '조합' → '단건+다건'
            self.con.execute(f"UPDATE {q(SHEET_IFS)} SET {q(col)}='단건+다건' WHERE {q(col)}='조합'")
        for col in ("요청 형식", "응답 형식", "요청 구조", "응답 구조"):
            val = ("CASE WHEN UPPER(COALESCE(구분,''))='FEP' THEN '전문' ELSE 'JSON' END" if "형식" in col else "'단건'")
            sql = f"UPDATE {q(SHEET_IFS)} SET {q(col)} = {val} WHERE COALESCE({q(col)}, '')=''"
            args = ()
            if group is not None:
                sql += f" AND {q(GROUP_COL)}=?"
                args = (group,)
            n += self.con.execute(sql, args).rowcount
        self.con.commit()
        return n

    def interface_formats(self, group=None):
        """{인터페이스 ID: (요청 형식, 응답 형식)} (빈 값은 None)"""
        out = {}
        for r in self.rows(SHEET_IFS, group=group)[1]:
            if r.get("인터페이스 ID"):
                out[str(r["인터페이스 ID"]).strip()] = (r.get("요청 형식") or None, r.get("응답 형식") or None)
        return out

    def interface_structs(self, group=None):
        """{인터페이스 ID: (요청 구조, 응답 구조, 반복 항목)}"""
        out = {}
        for r in self.rows(SHEET_IFS, group=group)[1]:
            if r.get("인터페이스 ID"):
                out[str(r["인터페이스 ID"]).strip()] = (r.get("요청 구조") or "", r.get("응답 구조") or "", r.get("반복 항목") or "")
        return out

    def interface_http(self, group=None):
        """{인터페이스 ID: (엔드포인트, HTTP 메서드)} (둘 다 빈 줄은 빠짐)"""
        out = {}
        for r in self.rows(SHEET_IFS, group=group)[1]:
            e, m = str(r.get("엔드포인트") or "").strip(), str(r.get("HTTP 메서드") or "").strip().upper()
            if r.get("인터페이스 ID") and (e or m):
                out[str(r["인터페이스 ID"]).strip()] = (e, m)
        return out

    def fill_endpoints(self, group, pattern, method, only_kind=None, rowids=None, overwrite=False):
        """엔드포인트·HTTP 메서드를 채운다. pattern 의 {IF_ID}는 그 줄의 인터페이스 ID. 돌려주는 값: 바꾼 줄 수"""
        for c in ("엔드포인트", "HTTP 메서드"):
            self.add_column(SHEET_IFS, c)
        n = 0
        for r in self.rows(SHEET_IFS, group=group)[1]:
            if rowids is not None and r["_row"] not in rowids:
                continue
            if only_kind and str(r.get("구분") or "").upper() != only_kind:
                continue
            iid = str(r.get("인터페이스 ID") or "").strip()
            if not iid:
                continue
            ep = r.get("엔드포인트") if (r.get("엔드포인트") and not overwrite) else (pattern.replace("{IF_ID}", iid) if pattern else r.get("엔드포인트"))
            me = r.get("HTTP 메서드") if (r.get("HTTP 메서드") and not overwrite) else (method or r.get("HTTP 메서드"))
            if ep != r.get("엔드포인트") or me != r.get("HTTP 메서드"):
                self.con.execute(f"UPDATE {q(SHEET_IFS)} SET {q('엔드포인트')}=?, {q('HTTP 메서드')}=? WHERE _row=?", (ep, me, r["_row"]))
                n += 1
        self.con.commit()
        return n

    def interface_servers(self, group=None):
        """{인터페이스 ID: 대상 서버 이름} (빈 값은 빠짐 = 기본 서버)"""
        out = {}
        for r in self.rows(SHEET_IFS, group=group)[1]:
            if r.get("인터페이스 ID") and str(r.get("대상 서버") or "").strip():
                out[str(r["인터페이스 ID"]).strip()] = str(r["대상 서버"]).strip()
        return out

    def set_interface_server(self, rowids, name):
        """인터페이스 목록 여러 행의 대상 서버를 한꺼번에 바꾼다 (빈 값 = 기본 서버)."""
        self.add_column(SHEET_IFS, "대상 서버")
        n = 0
        for r in rowids:
            n += self.con.execute(f"UPDATE {q(SHEET_IFS)} SET {q('대상 서버')}=? WHERE _row=?", (name or None, r)).rowcount
        self.con.commit()
        return n

    def columns(self, sheet):
        return [r[1] for r in self.con.execute(f"PRAGMA table_info({q(sheet)})") if r[1] != "_row"]

    def add_column(self, sheet, name):
        if name not in self.columns(sheet):
            self.con.execute(f"ALTER TABLE {q(sheet)} ADD COLUMN {q(name)}")

    def sheets(self):
        return list(SHEET_ORDER)

    # ------------------------------------------------------------ 그룹
    def groups(self):
        """[{이름, 설명, 만든날, 인터페이스, 케이스, 성공, 실패, 성능, 장애복구, 결함}]"""
        names = [r for r in self.con.execute("SELECT 이름, 설명, 만든날 FROM _groups ORDER BY 순서, 이름")]
        known = {n for n, _, _ in names}
        for sheet in SHEET_ORDER:                    # 표에만 있는 그룹 이름도 보여 준다
            for (g,) in self.con.execute(f"SELECT DISTINCT {q(GROUP_COL)} FROM {q(sheet)}"):
                if g and g not in known:
                    names.append((g, None, None))
                    known.add(g)
        out = []
        for n, desc, made in names:
            s = self.summary(n)
            out.append({"이름": n, "설명": desc, "만든날": made, "인터페이스": s["인터페이스"], "케이스": s["케이스"],
                        "성공": s["성공"], "실패": s["실패"], "성능": s["성능"], "장애복구": s["장애복구"], "결함": s["결함"],
                        "열린 결함": s["열린 결함"]})
        return out

    def group_names(self):
        return [g["이름"] for g in self.groups()]

    def create_group(self, name, desc=None, commit=True):
        order = self.con.execute("SELECT COALESCE(MAX(순서), 0) + 1 FROM _groups").fetchone()[0]
        self.con.execute("INSERT OR IGNORE INTO _groups VALUES (?,?,?,?)", (name, desc, dt.date.today().isoformat(), order))
        if desc is not None:
            self.con.execute("UPDATE _groups SET 설명=? WHERE 이름=?", (desc, name))
        if commit:
            self.con.commit()

    def rename_group(self, old, new, desc=None):
        if old != new:
            if new in self.group_names():
                raise ValueError(f"'{new}' 그룹이 이미 있습니다")
            for t in SHEET_ORDER + ["_runs"]:
                self.con.execute(f"UPDATE {q(t)} SET {q(GROUP_COL)}=? WHERE {q(GROUP_COL)}=?", (new, old))
            self.con.execute(f"UPDATE _settings SET {q(GROUP_COL)}=? WHERE {q(GROUP_COL)}=?", (new, old))
            self.con.execute("UPDATE _groups SET 이름=? WHERE 이름=?", (new, old))
        self.create_group(new, desc, commit=False)
        self.con.commit()

    def delete_group(self, name):
        """그룹과 그 그룹의 모든 데이터·기준값을 지운다."""
        for sheet in SHEET_ORDER:
            self.con.execute(f"DELETE FROM {q(sheet)} WHERE {q(GROUP_COL)}=?", (name,))
        self.con.execute(f"DELETE FROM _settings WHERE {q(GROUP_COL)}=?", (name,))
        self.con.execute("DELETE FROM _groups WHERE 이름=?", (name,))
        self.con.commit()

    def move_rows(self, sheet, rowids, group):
        self.create_group(group, commit=False)
        self.con.executemany(f"UPDATE {q(sheet)} SET {q(GROUP_COL)}=? WHERE _row=?", [(group, r) for r in rowids])
        self.con.commit()

    def clear_data(self, group=None):
        """group=None: 테스트 데이터 전부(표 5개·그룹·그룹 기준값·실행 이력). 서버 목록과 기본 기준값은 남긴다."""
        n = 0
        for sheet in SHEET_ORDER:
            w, a = _gw(group)
            n += self.con.execute(f"DELETE FROM {q(sheet)} {w}", a).rowcount
        if group is None:
            self.con.execute(f"DELETE FROM _settings WHERE {q(GROUP_COL)}<>''")
            self.con.execute("DELETE FROM _groups")
            self.con.execute("DELETE FROM _runs")
        self.con.commit()
        return n

    # ------------------------------------------------------------ 행
    def rows(self, sheet, where="", args=(), group=None):
        cols = self.columns(sheet)
        if group is not None:
            gw, ga = _gw(group, "AND" if where else "WHERE")
            where, args = f"{where} {gw}", tuple(args) + ga
        cur = self.con.execute(f"SELECT _row, {', '.join(q(c) for c in cols)} FROM {q(sheet)} {where} ORDER BY _row", args)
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
        if values.get(GROUP_COL):
            self.create_group(values[GROUP_COL], commit=False)
        if commit:
            self.con.commit()
        return rowid

    def delete_rows(self, sheet, rowids):
        self.con.executemany(f"DELETE FROM {q(sheet)} WHERE _row=?", [(r,) for r in rowids])
        self.con.commit()

    def key_exists(self, sheet, key_value, exclude_row=None, group=None):
        """같은 그룹 안에서 키가 겹치는지 (그룹이 다르면 같은 ID를 써도 된다)."""
        key = SHEETS[sheet][0]
        gw, ga = _gw(group, "AND")
        r = self.con.execute(f"SELECT _row FROM {q(sheet)} WHERE {q(key)}=? AND _row IS NOT ? {gw}",
                             (key_value, exclude_row) + ga).fetchone()
        return r is not None

    def count(self, sheet, where="", args=(), group=None):
        if group is not None:
            gw, ga = _gw(group, "AND" if where else "WHERE")
            where, args = f"{where} {gw}", tuple(args) + ga
        return self.con.execute(f"SELECT COUNT(*) FROM {q(sheet)} {where}", args).fetchone()[0]

    # ------------------------------------------------------------ 기준값 (그룹별, 없으면 기본값)
    def settings(self, sheet, group=None):
        base = {k: (v, o) for k, v, o in self.con.execute(
            f"SELECT 항목, 값, 순서 FROM _settings WHERE {q(GROUP_COL)}='' AND 시트=?", (sheet,))}
        if group:
            for k, v, o in self.con.execute(f"SELECT 항목, 값, 순서 FROM _settings WHERE {q(GROUP_COL)}=? AND 시트=?", (group, sheet)):
                base[k] = (v, o)
        return [(k, v) for k, (v, o) in sorted(base.items(), key=lambda x: (x[1][1] if x[1][1] is not None else 99, x[0]))]

    def set_setting(self, sheet, key, value, order=None, group=None):
        g = group or ""
        if order is None:
            old = self.con.execute("SELECT 순서 FROM _settings WHERE 시트=? AND 항목=? ORDER BY " + q(GROUP_COL), (sheet, key)).fetchone()
            order = old[0] if old else self.con.execute("SELECT COALESCE(MAX(순서), -1) + 1 FROM _settings WHERE 시트=?",
                                                        (sheet,)).fetchone()[0]
        self.con.execute("INSERT OR REPLACE INTO _settings VALUES (?,?,?,?,?)", (g, sheet, key, _plain(value), order))
        self.con.commit()

    def setting(self, sheet, *keywords, default=None, group=None):
        for k, v in self.settings(sheet, group):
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
    def add_run(self, job, server, started, group=None):
        rid = self.con.execute(f"INSERT INTO _runs (시작, 작업, {q('대상 서버')}, 결과, {q(GROUP_COL)}) VALUES (?,?,?,?,?)",
                               (started, job, server, "실행 중", group)).lastrowid
        self.con.commit()
        return rid

    def finish_run(self, rid, result, summary, report=None):
        self.con.execute("UPDATE _runs SET 종료=?, 결과=?, 요약=?, 보고서=? WHERE _row=?",
                         (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), result,
                          json.dumps(summary, ensure_ascii=False, default=str), report, rid))
        self.con.commit()

    def runs(self, limit=50, group=None):
        gw, ga = _gw(group)
        cur = self.con.execute(f"SELECT _row, 시작, 종료, 작업, {q('대상 서버')}, 결과, 요약, 보고서, {q(GROUP_COL)} FROM _runs {gw} "
                               "ORDER BY _row DESC LIMIT ?", ga + (limit,))
        return [dict(zip(["_row", "시작", "종료", "작업", "대상 서버", "결과", "요약", "보고서", "그룹"], r)) for r in cur]

    def meta(self, k, default=None):
        r = self.con.execute("SELECT v FROM _meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_meta(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO _meta VALUES (?,?)", (k, v))
        self.con.commit()

    # ------------------------------------------------------------ 현황
    def summary(self, group=None):
        """전역 상태 표시용 숫자들. group=None이면 전체."""
        s = {}
        c = lambda sh, w="", a=(): self.count(sh, w, a, group)  # noqa: E731
        s["인터페이스"] = c(SHEET_IFS, f"WHERE COALESCE({q('인터페이스 ID')},'')<>'' AND {q('인터페이스 ID')} NOT LIKE '[%'")
        s["케이스"] = c(SHEET_CASES, f"WHERE COALESCE({q('TC ID')},'')<>''")
        for k in ("성공", "실패"):
            s[k] = c(SHEET_CASES, f"WHERE {q('수행 결과')}=?", (k,))
        s["미수행"] = s["케이스"] - s["성공"] - s["실패"]
        s["열린 결함"] = c(SHEET_DEFECTS, f"WHERE COALESCE({q('결함 ID')},'')<>'' AND COALESCE(상태,'') NOT IN ('종료', '취소')")
        s["결함"] = c(SHEET_DEFECTS, f"WHERE COALESCE({q('결함 ID')},'')<>''")
        for sheet, name in ((SHEET_PERF, "성능"), (SHEET_DR, "장애복구")):
            s[name + " 적합"] = c(sheet, "WHERE 판정='적합'")
            s[name + " 부적합"] = c(sheet, "WHERE 판정='부적합'")
            s[name] = c(sheet, f"WHERE COALESCE({q('시나리오 ID')},'')<>''")
        return s

    def refresh_derived(self):
        from .performance import is_user_mode
        """엑셀에서는 수식이던 칸(판정·커버리지 등)을 다시 계산한다 (그룹마다 그 그룹의 기준값으로)."""
        c = self.con
        stats = {}
        for g, iid, res in c.execute(f"SELECT {q(GROUP_COL)}, {q('인터페이스 ID')}, {q('수행 결과')} FROM {q(SHEET_CASES)}"):
            a = stats.setdefault((g, str(iid)), [0, 0])
            a[0] += 1
            a[1] += res == "성공"
        for rowid, g, iid in c.execute(f"SELECT _row, {q(GROUP_COL)}, {q('인터페이스 ID')} FROM {q(SHEET_IFS)}").fetchall():
            n, ok = stats.get((g, str(iid)), [0, 0])
            c.execute(f"UPDATE {q(SHEET_IFS)} SET {q('케이스 수')}=?, {q('성공 수')}=?, 커버리지=? WHERE _row=?",
                      (n, ok, round(ok / n, 3) if n else None, rowid))
        for row in self.rows(SHEET_PERF)[1]:
            g = row.get(GROUP_COL)
            target = num(self.setting(SHEET_PERF, "목표", "TPS", group=g), 0)
            lim = [num(self.setting(SHEET_PERF, *k, group=g)) for k in (("평균",), ("95%",), ("오류율",), ("CPU",))]
            meas = [num(row.get(k)) for k in ("측정 TPS", "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대")]
            level = num(row.get("부하 수준 (목표 대비)"))
            if all(m is None for m in meas):
                verdict = "미측정"
            else:
                verdict = "적합" if all(m is None or lm is None or m <= lm for m, lm in zip(meas[1:], lim)) else "부적합"
            c.execute(f"UPDATE {q(SHEET_PERF)} SET 판정=?, {q('부하 TPS')}=? WHERE _row=?",
                      (verdict, None if is_user_mode(row.get("부하 방식")) else
                       (round(target * level, 1) if level is not None and target else row.get("부하 TPS")), row["_row"]))
        for row in self.rows(SHEET_DR)[1]:
            allow = num(self.setting(SHEET_DR, "허용", "시간", group=row.get(GROUP_COL)), 30)
            g_, h, i, j, k, l_ = (num(row.get(x)) for x in ("장애 시점 거래 수", "상태 확정 건수", "상태 불명 건수", "중복 처리 건수",
                                                           "유실 건수", "절체·복구 시간 (초)"))
            if all(x is None for x in (g_, h, i, j, k, l_)):
                verdict = "미측정"
            else:
                ok = h == g_ and not i and not j and not k and (l_ or 0) <= allow and row.get("대사 결과") == "일치"
                verdict = "적합" if ok else "부적합"
            c.execute(f"UPDATE {q(SHEET_DR)} SET 판정=? WHERE _row=?", (verdict, row["_row"]))
        c.commit()

    def backup(self):
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = os.path.splitext(self.path)[0] + f"_백업_{stamp}.db"
        n = 2
        while os.path.exists(dst):                   # 같은 초에 두 번 백업해도 덮어쓰지 않음
            dst = os.path.splitext(self.path)[0] + f"_백업_{stamp}_{n}.db"
            n += 1
        self.con.commit()
        b = sqlite3.connect(dst)
        self.con.backup(b)
        b.close()
        return dst

    def close(self):
        self.con.commit()
        self.con.close()

    # ------------------------------------------------------------ 엑셀
    def import_excel(self, xlsx, replace=True, log=print, group=DEFAULT_GROUP):
        """엑셀(.xlsx 또는 CSV 폴더)의 5개 시트를 DB의 한 그룹으로 가져온다.
        replace=True면 그 그룹의 기존 행을 지우고, False면 같은 ID만 엑셀 값으로 고친다."""
        from .excel_io import Book
        book = Book(xlsx)
        done = {}
        self.create_group(group, commit=False)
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
                    self.con.execute(f"DELETE FROM {q(sheet)} WHERE {q(GROUP_COL)}=?", (group,))
                n = 0
                for r in t.rows():
                    vals = {h: t.get(r, h) for h in t.cols if h != GROUP_COL}
                    if not str(vals.get(key) or "").strip():
                        continue
                    vals[GROUP_COL] = group
                    old = None if replace else self.con.execute(
                        f"SELECT _row FROM {q(sheet)} WHERE {q(key)}=? AND {q(GROUP_COL)}=?", (str(vals[key]), group)).fetchone()
                    self.save_row(sheet, old[0] if old else None, vals, commit=False)
                    n += 1
                for k, v in book.inputs(sheet, t.header_row).items():
                    if v is not None and "기준 (예시값" not in str(k) and not str(k).endswith("시나리오"):
                        self.set_setting(sheet, k, v, group=group)
                done[sheet] = n
                log(f"  {sheet}: {n}행")
        finally:
            book.close()
        self.con.commit()
        self.refresh_derived()
        self.fill_formats(group)
        return done

    def load_rows(self, group, data, settings=None, desc=None, replace=True):
        """{표: [행 dict]} 를 한 그룹으로 넣는다 (데이터 탑재용).
        replace=True: 그 그룹의 기존 행을 지우고 넣음 / False: 합치기 (같은 ID는 새 값으로 고치고, 없는 ID는 추가)"""
        self.create_group(group, desc, commit=False)
        done = {}
        for sheet, rows in data.items():
            key = SHEETS[sheet][0]
            if replace:
                self.con.execute(f"DELETE FROM {q(sheet)} WHERE {q(GROUP_COL)}=?", (group,))
            for r in rows:
                old = None if replace else self.con.execute(
                    f"SELECT _row FROM {q(sheet)} WHERE {q(key)}=? AND {q(GROUP_COL)}=?", (str(r.get(key)), group)).fetchone()
                if old:
                    cur = self.get_row(sheet, old[0]) or {}
                    r = {**{k: v for k, v in cur.items() if k != "_row"}, **r}
                self.save_row(sheet, old[0] if old else None, {**r, GROUP_COL: group}, commit=False)
            done[sheet] = len(rows)
        for sheet, items in (settings or {}).items():
            for k, v in items:
                self.set_setting(sheet, k, v, group=group)
        self.con.commit()
        self.refresh_derived()
        return done

    def export_excel(self, xlsx, group=None):
        """DB 내용을 새 엑셀 파일로 내보낸다 (시트 5개 + 요약 + 실행이력). group을 주면 그 그룹만."""
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        self.refresh_derived()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "요약"
        head = Font(bold=True, color="FFFFFF")
        fill = PatternFill("solid", fgColor="1565C0")
        ws.append(["항목", "값"])
        ws.append(["그룹", group or "전체"])
        for k, v in self.summary(group).items():
            ws.append([k, v])
        ws.append(["내보낸 시각", dt.datetime.now().strftime("%Y-%m-%d %H:%M")])
        for sheet in SHEET_ORDER:
            w = wb.create_sheet(sheet)
            st = self.settings(sheet, group)
            for k, v in st:
                w.append([k, v])
            if st:
                w.append([])
            cols, rows = self.rows(sheet, group=group)
            cols = [c for c in cols if c != GROUP_COL] + ([GROUP_COL] if group is None else [])
            w.append(cols)
            hr = w.max_row
            for ci in range(1, len(cols) + 1):
                w.cell(hr, ci).font, w.cell(hr, ci).fill = head, fill
            for r in rows:
                w.append([r.get(c) for c in cols])
            for i, c in enumerate(cols, 1):
                width = max([len(str(c))] + [min(len(str(r.get(c) or "")), 50) for r in rows[:200]]) + 2
                w.column_dimensions[openpyxl.utils.get_column_letter(i)].width = min(width * 1.3, 60)
            w.freeze_panes = w.cell(hr + 1, 1)
        w = wb.create_sheet("실행이력")
        w.append(["시작", "종료", "작업", "그룹", "대상 서버", "결과", "요약"])
        for r in self.runs(500, group):
            w.append([r["시작"], r["종료"], r["작업"], r["그룹"], r["대상 서버"], r["결과"], r["요약"]])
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
    """excel_io.Table과 같은 모양. 행 번호 = DB의 _row. group을 주면 그 그룹의 행만 보이고, 새 행은 그 그룹에 들어간다.
    결함관리대장은 결함 ID로 찾아야 하므로 그룹과 관계없이 모든 행을 본다(새 결함은 그 그룹으로 등록)."""

    def __init__(self, db, sheet, group=None):
        self.db, self.sheet, self.group = db, sheet, group
        self.key = SHEETS.get(sheet, (None,))[0]
        self.header_row = 0
        cols = self.db.columns(self.sheet)
        self.cols = {c: i + 1 for i, c in enumerate(cols)}
        view = None if sheet == SHEET_DEFECTS else group
        self.data = {r["_row"]: r for r in self.db.rows(self.sheet, group=view)[1]}
        self._all_max = self.db.con.execute(f"SELECT COALESCE(MAX(_row), 0) FROM {q(sheet)}").fetchone()[0]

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
        return max([self._all_max] + list(self.data))

    def get(self, r, name, default=None):
        v = self.data.get(r, {}).get(name)
        return default if v is None else v

    def set(self, r, name, value):
        self.ensure_col(name)
        value = _plain(value)
        vals = {name: value}
        if r not in self.data and self.group:
            vals[GROUP_COL] = self.group
        self.db.save_row(self.sheet, r, vals, commit=False)
        self.data.setdefault(r, {"_row": r}).update(vals)
        self._all_max = max(self._all_max, r)


class DbBook:
    kind = "db"

    def __init__(self, path, group=None):
        self.path, self.group = path, group
        self.db = TestDB(path)

    def has_sheet(self, name):
        return name in SHEETS

    def table(self, sheet, first_header=None):
        return DbTable(self.db, sheet, self.group)

    def inputs(self, sheet, until_row=None):
        return dict(self.db.settings(sheet, self.group))

    def save(self, out_path=None, backup=True):
        self.db.con.commit()
        self.db.refresh_derived()
        return self.path

    def close(self):
        self.db.close()


def is_db_path(p):
    return bool(p) and str(p).lower().endswith((".db", ".sqlite", ".sqlite3"))


# ====================================================================== 서버 대상 바꾸기
def remap(obj, srv):
    """obj(설정 일부) 안의 127.0.0.1/localhost와 기본 포트(9100·9101·9102·9200·9201)를 서버 값으로 바꾼다 (제자리 수정)."""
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
                if str(k).startswith("_"):
                    continue
                o[k] = walk(v)
            return o
        if isinstance(o, list):
            return [walk(x) for x in o]
        if isinstance(o, str):
            return fix_str(o)
        return o
    return walk(obj)


def _keep_raw(cfg):
    """서버로 바꾸기 전 설정 원본 (밑줄로 시작하는 키 제외)을 cfg["_raw"]에 한 번만 남긴다."""
    import copy
    if "_raw" not in cfg:
        cfg["_raw"] = copy.deepcopy({k: v for k, v in cfg.items() if not str(k).startswith("_")})


def server_view(cfg, if_ids):
    """성능·장애 시나리오용: 거래 구성(if_ids)이 모두 같은 '대상 서버'(기본 서버가 아닌)를 쓰면,
    설정 전체(장애 유발 관리 포트·원장 조회 주소 포함)를 그 서버로 바꾼 사본을 돌려준다. 아니면 cfg 그대로."""
    import copy
    m = cfg.get("_if_servers") or {}
    ids = [i for i in if_ids if i]
    if not ids or any(i not in m for i in ids) or len({m[i].get("이름") for i in ids}) != 1:
        return cfg
    srv = m[ids[0]]
    view = remap(copy.deepcopy(cfg["_raw"]), srv)
    view.update({k: v for k, v in cfg.items() if str(k).startswith("_")})
    view["_server"] = srv.get("이름")
    return view


def apply_server(cfg, srv):
    """설정 파일 전체를 등록된 서버(기본 대상)로 바꾼다. 인터페이스별 '대상 서버'용으로 원래 값을 _raw_interfaces에 남긴다."""
    _keep_raw(cfg)
    if not srv:
        return cfg
    remap(cfg, srv)
    cfg["_server"] = srv.get("이름")
    cfg["_server_info"] = dict(srv)
    return cfg


def apply_if_servers(cfg, db, mapping):
    """{인터페이스 ID: 서버 이름} → cfg["_if_servers"] = {ID: 서버 정보}. 기본 서버와 같거나 없는 이름은 뺀다.
    돌려주는 값: 등록되지 않은 서버 이름 목록"""
    _keep_raw(cfg)
    out, missing, cache = {}, [], {}
    for iid, name in (mapping or {}).items():
        if not name or name == cfg.get("_server"):
            continue
        if name not in cache:
            cache[name] = db.server(name)
        if cache[name]:
            out[iid] = cache[name]
        elif name not in missing:
            missing.append(name)
    cfg["_if_servers"] = out
    return missing
