"""metatest 테스트 통제 GUI.

테스트 데이터는 테스트 DB(SQLite 파일 metatest.db)에 두고, 엑셀은 가져오기·내보내기로만 쓴다.
왼쪽 메뉴: 단계별 진행(마법사) / 테스트 데이터(표 보기·편집) / 서버 / 1건 보내 보기 / 결과·로그 / 도움말·챗봇.
아래 상태 표시줄에 대상 서버·실행 중인 작업·테스트 현황·열린 결함이 항상 보인다.

실행:  python metatest_gui.py      (Windows: gui.bat 더블클릭)
필요:  파이썬 3.10+ (tkinter 포함), openpyxl, PyYAML
선택:  pip install anthropic  → 챗봇이 Claude로 답한다 (ant auth login 또는 ANTHROPIC_API_KEY 필요)
"""
import asyncio
import datetime as dt
import glob
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from metatest import helpdocs  # noqa: E402
from metatest import db as DB  # noqa: E402
from metatest import datasets as DS  # noqa: E402
from metatest import msgformat as MF  # noqa: E402
from metatest import layout as LY  # noqa: E402
from metatest.gui_common import (COLORS, FRIENDLY, SHEET_HELP, Grid, Proc, RowDialog, State, admin_send,  # noqa: E402
                                 ai_available, chatbot_system, offline_answer, port_open, row_tag, search_help, tip)

SERVER_DIR = ROOT / "sample-server"
JAR = SERVER_DIR / "target" / "sample-fep-server.jar"
SETTINGS = ROOT / "gui_settings.json"
DEFAULT_DB = ROOT / "metatest.db"
SAMPLE_XLSX = ROOT / "samples" / "예시_테스트.xlsx"
LOAD_DIR = ROOT / "loadtest"
WIN = os.name == "nt"
DEFAULT_MODEL = "claude-opus-5-5"
SAMPLE_MIN_VERSION = "2026.12.06.5"     # 이 툴이 기대하는 샘플 서버 버전 (/server-info). 낮으면 '새 버전으로 다시 켜기' 안내
HTTP_HINT = {"404": "없는 주소 (엔드포인트 확인)", "405": "허용되지 않은 방식 (HTTP 메서드 확인)", "400": "잘못된 요청",
             "401": "인증 필요", "403": "권한 없음", "415": "지원하지 않는 형식 (요청 형식 확인)", "500": "서버 내부 오류",
             "502": "게이트웨이 오류", "503": "서버 사용 불가"}

PORT_ROLES = [  # (서버 표의 열, 표시 이름, 관리 포트 여부, 설명)
    ("FEP 포트", "FEP 전문", False, "테스트 전문을 받는 곳"),
    ("관리 포트", "FEP 관리", True, "장애 주입 명령을 받는 곳"),
    ("HTTP 포트", "EAI·조회", False, "EAI(JSON) 거래, 원장 조회"),
    ("기관 포트", "가상 기관", False, "FEP가 전문을 넘기는 상대"),
    ("기관 관리 포트", "기관 관리", True, "기관 쪽 장애 주입"),
]
FEP_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "BUGDUP", "RACEDUP", "STATUS"]
INST_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "STATUS"]
CMD_HELP = {
    "NORMAL": "정상으로 되돌림 (연습 후 꼭 누르기)", "DOWN": "포트 닫기 = 회선 끊김", "UP": "포트 다시 열기",
    "BLACKHOLE": "받기만 하고 응답 안 함 = 멈춤", "DROPREPLY": "처리 후 응답 직전 연결 끊기",
    "BUGDUP": "결함 흉내: 원장에 2번 기록", "RACEDUP": "결함 흉내: 중복 체크에 틈", "STATUS": "현재 상태 확인",
}
JOB_NAMES = {"generate": "자동 만들기", "functional": "기능 테스트", "performance": "성능 테스트", "failover": "장애·복구 테스트",
             "all": "전체 테스트", "burst": "동시 발사", "export-load": "부하 스크립트 만들기"}
ALL_GROUPS = "(모든 그룹)"
PAGES = [("wizard", "🏠  단계별 진행"), ("data", "📋  테스트 데이터"), ("groups", "🗂  테스트 그룹"), ("server", "🖥  서버"),
         ("single", "✉  1건 보내 보기"), ("convert", "🔄  입력 만들기·변환"),
         ("results", "📊  결과·로그"), ("help", "❓  도움말·챗봇")]


class App(tk.Tk):
    def __init__(self, db_path=None):
        super().__init__()
        self.title("metatest – 인터페이스 테스트 도우미")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1320, sw - 40), min(900, sh - 90)
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.minsize(min(980, w), min(620, h))
        self._setup_style()
        self.out_q, self.ui_q = queue.Queue(), queue.Queue()
        self.servers_running, self.job, self.job_t0 = {}, None, None
        self.last_txn, self.cur, self.chat_hist = None, None, []
        self.form_vars, self.form_meta, self.adv = {}, [], []
        self.s = self._load_settings()
        self.v_model = tk.StringVar(value=self.s.get("model") or DEFAULT_MODEL)
        self.v_txn = tk.StringVar()
        self.st = State(mode=self.s.get("mode_level", "초보"), job=None, ready="확인 중", ports={}, summary={}, last_run=None,
                        group=self.s.get("group"))

        self.db = None
        self._open_db(db_path or self.s.get("db") or str(DEFAULT_DB), first=True)
        srv_name = self.s.get("server")
        self.st.set("server", self.db.server(srv_name) or (self.db.servers() or [None])[0])
        self._srv_snapshot = dict(self.st.get("server") or {})

        self._build_header()
        self._build_statusbar()
        body = ttk.PanedWindow(self, orient=tk.VERTICAL)
        body.pack(fill=tk.BOTH, expand=True)
        main = ttk.Frame(body)
        body.add(main, weight=5)
        self._build_sidebar(main)
        self.content = ttk.Frame(main, padding=(14, 10, 14, 6))
        self.content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.pages = {}
        for key, _ in PAGES:
            f = ttk.Frame(self.content)
            self.pages[key] = f
        self._page_wizard(self.pages["wizard"])
        self._page_data(self.pages["data"])
        self._page_groups(self.pages["groups"])
        self._page_server(self.pages["server"])
        self._page_single(self.pages["single"])
        self._page_convert(self.pages["convert"])
        self._page_results(self.pages["results"])
        self._page_help(self.pages["help"])
        self.console_box = ttk.Frame(body)
        self._build_console(self.console_box)
        self.body = body
        self._sb_server()
        self._sb_job()

        self.st.on("mode", lambda k, v: (self._apply_mode(), self._single_reload(), self._wiz_refresh(rebuild=True)))
        self.st.on(["summary", "ready", "job", "last_run", "server", "ports"], lambda k, v: self._wiz_refresh())
        self.st.on("server", lambda k, v: self._on_server_changed())
        self.st.on("group", lambda k, v: self._on_group_changed())
        self._apply_mode()
        self.show_page(self.s.get("page", "wizard"))
        self.refresh_summary()
        self.after(100, self._drain)
        self.after(1000, self._tick)
        threading.Thread(target=self._status_loop, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ================================================================== 모양
    def _setup_style(self):
        fams = set(tkfont.families(self))
        self.fam = next((f for f in ("맑은 고딕", "Malgun Gothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR") if f in fams),
                        tkfont.nametofont("TkDefaultFont").actual("family"))
        self.mono = next((f for f in ("D2Coding", "Consolas", "NanumGothicCoding", "DejaVu Sans Mono") if f in fams), "Courier")
        fam = self.fam
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=fam, size=11)
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", font=(fam, 11))
        st.configure("TButton", padding=(10, 5))
        st.configure("Treeview", rowheight=26, font=(fam, 10))
        st.configure("Treeview.Heading", font=(fam, 10, "bold"), background="#cfd8dc")
        st.configure("TNotebook.Tab", padding=(14, 6), font=(fam, 11, "bold"))
        for nm, c, d in (("Primary", "primary", "primary_d"), ("Good", "good", "good_d"), ("Danger", "bad", "bad_d")):
            st.configure(f"{nm}.TButton", background=COLORS[c], foreground="white", font=(fam, 11, "bold"), padding=(12, 6))
            st.map(f"{nm}.TButton", background=[("active", COLORS[d]), ("disabled", COLORS["off"])])
        st.configure("Big.Primary.TButton", font=(fam, 13, "bold"), padding=(18, 10))
        st.configure("Card.TLabelframe", padding=10)
        st.configure("Card.TLabelframe.Label", font=(fam, 12, "bold"), foreground=COLORS["primary_d"])
        st.configure("Title.TLabel", font=(fam, 17, "bold"), foreground=COLORS["primary_d"])
        st.configure("Desc.TLabel", font=(fam, 11), foreground=COLORS["ink"])
        st.configure("Hint.TLabel", foreground=COLORS["muted"], font=(fam, 10))
        st.configure("Bar.TFrame", background=COLORS["bar"])
        st.configure("Bar.TLabel", background=COLORS["bar"], font=(fam, 10))
        st.configure("Seg.TRadiobutton", padding=(12, 6), font=(fam, 11, "bold"))
        st.configure("Toolbutton", padding=(12, 6), font=(fam, 11, "bold"))
        st.map("Toolbutton", background=[("selected", COLORS["primary"])], foreground=[("selected", "white")])

    def page_title(self, parent, title, desc, topic=None):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(f, text=title, style="Title.TLabel").pack(side=tk.LEFT)
        if topic:
            ttk.Button(f, text="? 이 화면 설명", command=lambda: self.show_help(topic)).pack(side=tk.RIGHT)
        ttk.Label(parent, text=desc, style="Desc.TLabel", wraplength=980, justify=tk.LEFT).pack(fill=tk.X, pady=(0, 10))

    def advanced(self, widget, **pack):
        """고급 모드에서만 보이는 부품."""
        self.adv.append((widget, pack))
        return widget

    def _apply_mode(self):
        adv = self.st.get("mode") == "고급"
        self.adv = [(w, pk) for w, pk in self.adv if w.winfo_exists()]
        for w, pack in self.adv:
            if adv:
                (w.grid(**pack["grid"]) if "grid" in pack else w.pack(**pack))
            else:
                (w.grid_remove() if "grid" in pack else w.pack_forget())
        self.btn_mode.configure(text="고급 모드 켜짐" if adv else "쉬운 모드 (고급 기능 숨김)")
        if hasattr(self, "srv_nb"):
            self.srv_nb.tab(self.srv_adv_tab, state="normal" if adv else "hidden")
        self.s["mode_level"] = self.st.get("mode")

    # ================================================================== 설정·DB
    def _load_settings(self):
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        srv = self.st.get("server") or {}
        self.s.update({"db": self.db.path if self.db else None, "server": srv.get("이름"), "model": self.v_model.get(),
                       "mode_level": self.st.get("mode"), "group": self.st.get("group")})
        try:
            SETTINGS.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _open_db(self, path, first=False):
        if self.db:
            self.db.close()
        self.db = DB.TestDB(path)
        self.st.set("db", self.db.path)
        if self.st.get("group") and self.st.get("group") not in self.db.group_names():
            self.st.set("group", None)

    def refresh_summary(self):
        try:
            self.db.refresh_derived()
            self.st.set("summary", self.db.summary(self.st.get("group")))
            runs = self.db.runs(1, self.st.get("group"))
            self.st.set("last_run", runs[0] if runs else None)
        except Exception as e:
            self.log("GUI", f"DB 읽기 오류: {e}")

    def cfg_path(self, srv=None):
        srv = srv or self.st.get("server") or {}
        p = Path(srv.get("설정 파일") or "config.sample-server.yaml")
        return p if p.is_absolute() else ROOT / p

    def load_cfg(self):
        from metatest.config import load_config
        cfg = DB.apply_server(load_config(str(self.cfg_path())), dict(self.st.get("server") or {}))
        if self.db:                                  # 인터페이스 목록의 요청·응답 형식 (지금 그룹 것이 우선)
            fm = self.db.interface_formats()
            fm.update(self.db.interface_formats(self.st.get("group")) if self.st.get("group") else {})
            cfg["_if_formats"] = fm
            ss = self.db.interface_structs()            # 요청·응답 구조와 반복 항목 (다건·조합)
            ss.update(self.db.interface_structs(self.st.get("group")) if self.st.get("group") else {})
            cfg["_if_struct"] = ss
            hh = self.db.interface_http()              # 엔드포인트·HTTP 메서드
            hh.update(self.db.interface_http(self.st.get("group")) if self.st.get("group") else {})
            cfg["_if_http"] = hh
            cfg["_if_http_check"] = True             # TCP가 아닌 인터페이스는 엔드포인트·방식이 있어야 실행
            sm = self.db.interface_servers()            # 인터페이스별 '대상 서버' (비면 위에서 고른 기본 서버)
            sm.update(self.db.interface_servers(self.st.get("group")) if self.st.get("group") else {})
            DB.apply_if_servers(cfg, self.db, sm)
        return cfg

    # ================================================================== 머리·메뉴·상태 표시줄
    def _build_header(self):
        f = tk.Frame(self, bg=COLORS["primary_d"], padx=14, pady=8)
        f.pack(fill=tk.X)
        tk.Label(f, text="metatest", fg="white", bg=COLORS["primary_d"], font=(self.fam, 16, "bold")).pack(side=tk.LEFT)
        tk.Label(f, text="  인터페이스 테스트 도우미", fg="#bbdefb", bg=COLORS["primary_d"], font=(self.fam, 12)).pack(side=tk.LEFT)
        self.btn_mode = tk.Button(f, text="", relief=tk.FLAT, bg="#1976d2", fg="white", activebackground="#1e88e5",
                                  font=(self.fam, 10, "bold"), padx=10,
                                  command=lambda: self.st.set("mode", "초보" if self.st.get("mode") == "고급" else "고급"))
        self.btn_mode.pack(side=tk.RIGHT)
        tip(self.btn_mode, "쉬운 모드: 꼭 필요한 버튼만 보입니다.\n고급 모드: 장애 주입, 동시 발사, 부하 스크립트, 실행 옵션 등이 더 보입니다.")
        self.grp_combo_var = tk.StringVar()
        gcb = ttk.Combobox(f, textvariable=self.grp_combo_var, state="readonly", width=22, font=(self.fam, 11))
        gcb.pack(side=tk.RIGHT, padx=(4, 16))
        gcb.bind("<<ComboboxSelected>>", lambda e: self.st.set("group", None if self.grp_combo_var.get() == ALL_GROUPS
                                                                 else self.grp_combo_var.get()))
        self.grp_combo = gcb
        tip(gcb, "지금 작업할 테스트 그룹. 표·테스트 실행·현황이 이 그룹 기준으로 바뀝니다. '(모든 그룹)'은 전부")
        tk.Label(f, text="테스트 그룹", fg="white", bg=COLORS["primary_d"], font=(self.fam, 11)).pack(side=tk.RIGHT)
        self.srv_combo_var = tk.StringVar()
        cb = ttk.Combobox(f, textvariable=self.srv_combo_var, state="readonly", width=24, font=(self.fam, 11))
        cb.pack(side=tk.RIGHT, padx=(4, 16))
        cb.bind("<<ComboboxSelected>>", lambda e: self.select_server(self.srv_combo_var.get()))
        self.srv_combo = cb
        tk.Label(f, text="테스트 대상 서버", fg="white", bg=COLORS["primary_d"], font=(self.fam, 11)).pack(side=tk.RIGHT)
        self._fill_server_combo()
        self._fill_group_combo()

    def _fill_group_combo(self):
        self.grp_combo.configure(values=[ALL_GROUPS] + self.db.group_names())
        self.grp_combo_var.set(self.st.get("group") or ALL_GROUPS)

    def _on_group_changed(self):
        self._refresh_if_servers()
        self._fill_group_combo()
        self.refresh_summary()
        self._save_settings()
        if hasattr(self, "grid_data") and self.pages["data"].winfo_ismapped():
            self.data_load()
        if hasattr(self, "grid_grp"):
            self.groups_load()
        self.results_refresh()
        self._sb_server()
        self.log("GUI", f"테스트 그룹: {self.st.get('group') or ALL_GROUPS}")

    def _fill_server_combo(self):
        self.srv_combo.configure(values=[s["이름"] for s in self.db.servers()])
        self.srv_combo_var.set((self.st.get("server") or {}).get("이름", ""))

    def _build_sidebar(self, parent):
        side = tk.Frame(parent, bg=COLORS["side"], width=200)
        side.pack(side=tk.LEFT, fill=tk.Y)
        side.pack_propagate(False)
        self.nav = {}
        tk.Label(side, text="메뉴", bg=COLORS["side"], fg="#90a4ae", font=(self.fam, 10), anchor="w", padx=16, pady=8).pack(fill=tk.X)
        for key, label in PAGES:
            b = tk.Label(side, text=label, bg=COLORS["side"], fg="white", font=(self.fam, 12, "bold"), anchor="w", padx=16, pady=12,
                         cursor="hand2")
            b.pack(fill=tk.X)
            b.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            self.nav[key] = b
        tk.Label(side, text="", bg=COLORS["side"]).pack(fill=tk.BOTH, expand=True)
        self.lbl_db = tk.Label(side, text="", bg=COLORS["side"], fg="#90a4ae", font=(self.fam, 9), wraplength=180, justify=tk.LEFT,
                               anchor="w", padx=12, pady=10)
        self.lbl_db.pack(fill=tk.X)
        tip(self.lbl_db, "테스트 데이터가 저장되는 파일입니다. '테스트 데이터' 화면에서 바꾸거나 엑셀로 내보낼 수 있습니다.")
        self.st.on("db", lambda k, v: self.lbl_db.configure(text=f"테스트 DB\n{Path(v).name}"))
        self.lbl_db.configure(text=f"테스트 DB\n{Path(self.db.path).name}")

    def show_page(self, key):
        for k, f in self.pages.items():
            f.pack_forget()
            self.nav[k].configure(bg=COLORS["side_sel"] if k == key else COLORS["side"])
        self.pages[key].pack(fill=tk.BOTH, expand=True)
        self.s["page"] = key
        if key == "data":
            self.data_load()
        elif key == "results":
            self.results_refresh()
        elif key == "server":
            self.srv_list_load()
        elif key == "groups":
            self.groups_load()
        elif key == "convert":
            self.conv_reload()

    def _build_statusbar(self):
        bar = ttk.Frame(self, style="Bar.TFrame", padding=(10, 5))
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.sb_server = tk.Label(bar, text="", bg=COLORS["bar"], font=(self.fam, 10, "bold"))
        self.sb_server.pack(side=tk.LEFT)
        tip(self.sb_server, "테스트 대상 서버와 포트 상태. 초록 = 준비 완료")
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        self.sb_job = tk.Label(bar, text="", bg=COLORS["bar"], font=(self.fam, 10, "bold"))
        self.sb_job.pack(side=tk.LEFT)
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        self.sb_sum = tk.Label(bar, text="", bg=COLORS["bar"], font=(self.fam, 10))
        self.sb_sum.pack(side=tk.LEFT)
        tip(self.sb_sum, "테스트 케이스 수행 결과 (성공 / 실패 / 아직 안 함)")
        ttk.Separator(bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        self.sb_def = tk.Label(bar, text="", bg=COLORS["bar"], font=(self.fam, 10, "bold"), cursor="hand2")
        self.sb_def.pack(side=tk.LEFT)
        self.sb_def.bind("<Button-1>", lambda e: self.open_table(DB.SHEET_DEFECTS))
        tip(self.sb_def, "아직 끝나지 않은 결함(문제) 수. 누르면 결함 목록으로 갑니다")
        self.btn_console = ttk.Button(bar, text="실행 출력 보기 ▲", command=self.toggle_console)
        self.btn_console.pack(side=tk.RIGHT)
        self.sb_last = tk.Label(bar, text="", bg=COLORS["bar"], fg=COLORS["muted"], font=(self.fam, 9), anchor="e")
        self.sb_last.pack(side=tk.RIGHT, padx=10, fill=tk.X, expand=True)
        self.st.on(["server", "ready", "other_servers", "server_ver"], lambda k, v: self._sb_server())
        self.st.on("job", lambda k, v: self._sb_job())
        self.st.on("summary", lambda k, v: self._sb_summary())
        self.st.on("last_run", lambda k, v: self._sb_job())

    def _sb_server(self):
        srv = (self.st.get("server") or {}).get("이름", "(없음)")
        ready = self.st.get("ready")
        color = {"준비 완료": COLORS["good"], "꺼짐": COLORS["muted"]}.get(ready, COLORS["warn"])
        extra = ""
        ot = self.st.get("other_servers") or {}
        if ot:
            down = [n for n, (up, tot, _) in ot.items() if not tot or up < tot]
            extra = f"   ·   인터페이스별 서버 {len(ot)}개" + (f" (꺼짐·미등록: {', '.join(down)})" if down else " 모두 켜짐")
            if down:
                color = COLORS["warn"]
        sv = self.st.get("server_ver") or ""
        if sv.startswith("old") and ready == "준비 완료":
            extra += "   ·   ⚠ 예전 버전 샘플 서버 (서버 화면 [🔄 새 버전으로 다시 켜기])"
            color = COLORS["bad"]
        self.sb_server.configure(text=f"● {srv}: {ready}{extra}   ·   그룹: {self.st.get('group') or '전체'}", fg=color)

    def _sb_job(self):
        if self.job:
            secs = int(time.time() - self.job_t0)
            self.sb_job.configure(text=f"⏳ {self.st.get('job')} 실행 중 ({secs // 60}:{secs % 60:02d})", fg=COLORS["warn"])
        else:
            lr = self.st.get("last_run")
            if lr:
                ok = lr.get("결과") == "완료"
                self.sb_job.configure(text=f"{'✔' if ok else '✖'} 마지막 실행: {JOB_NAMES.get(lr['작업'], lr['작업'])} "
                                           f"{(lr.get('종료') or '')[11:16]} {lr.get('결과')}",
                                      fg=COLORS["good"] if ok else COLORS["bad"])
            else:
                self.sb_job.configure(text="실행한 작업 없음", fg=COLORS["muted"])

    def _sb_summary(self):
        s = self.st.get("summary") or {}
        self.sb_sum.configure(text=f"케이스 {s.get('케이스', 0)}건: 성공 {s.get('성공', 0)} · 실패 {s.get('실패', 0)} · 안 함 {s.get('미수행', 0)}")
        n = s.get("열린 결함", 0)
        self.sb_def.configure(text=f"열린 결함 {n}건", fg=COLORS["bad"] if n else COLORS["good"])

    def _tick(self):
        if self.job:
            self._sb_job()
        self.after(1000, self._tick)

    # ================================================================== 실행 출력
    def _build_console(self, f):
        bar = ttk.Frame(f, padding=(10, 4))
        bar.pack(fill=tk.X)
        ttk.Label(bar, text="실행 출력", font=(self.fam, 11, "bold")).pack(side=tk.LEFT)
        ttk.Label(bar, text="  빨강 = 오류·실패, 주황 = 주의, 초록 = 성공, 파랑 = 안내", style="Hint.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="지우기", command=lambda: self.console.delete("1.0", tk.END)).pack(side=tk.RIGHT)
        self.v_follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="자동 스크롤", variable=self.v_follow).pack(side=tk.RIGHT, padx=6)
        self.console = ScrolledText(f, height=9, font=(self.mono, 10), bg="#fafafa")
        self.console.pack(fill=tk.BOTH, expand=True)
        for tag, color in (("err", COLORS["bad"]), ("ok", COLORS["good"]), ("gui", COLORS["primary"]), ("warn", COLORS["warn"])):
            self.console.tag_configure(tag, foreground=color)
        self.console_shown = False

    def toggle_console(self, show=None):
        show = (not self.console_shown) if show is None else show
        if show and not self.console_shown:
            self.body.add(self.console_box, weight=2)
        elif not show and self.console_shown:
            self.body.forget(self.console_box)
        self.console_shown = show
        self.btn_console.configure(text="실행 출력 숨기기 ▼" if show else "실행 출력 보기 ▲")

    def log(self, src, line):
        self.out_q.put((src, line))

    @staticmethod
    def _line_tag(src, line):
        if src == "GUI":
            return "gui"
        if re.search(r"ERROR|Exception|실패|불일치|BURST_DOUBLE|이중 처리 의심|오류", line):
            return "err"
        if re.search(r"WARN|TIMEOUT|UNKNOWN", line):
            return "warn"
        if re.search(r"성공|대사 일치|BURST_OK|이중 처리 없음|기동 완료|준비 완료|Started ", line):
            return "ok"
        return None

    def _drain(self):
        try:
            while True:
                src, line = self.out_q.get_nowait()
                tag = self._line_tag(src, line)
                self.console.insert(tk.END, f"[{src}] {line}\n", tag)
                if self.v_follow.get():
                    self.console.see(tk.END)
                self.sb_last.configure(text=f"[{src}] {line[:110]}", fg=COLORS["bad"] if tag == "err" else COLORS["muted"])
                self._watch_job_line(src, line)
        except queue.Empty:
            pass
        try:
            while True:
                self.ui_q.get_nowait()()
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def ui(self, fn):
        self.ui_q.put(fn)

    def bg(self, fn, *a):
        threading.Thread(target=fn, args=a, daemon=True).start()

    # ================================================================== 작업 실행 (한 번에 하나)
    def run_job(self, cmd, extra=(), need_server=True, on_done=None):
        if self.job and self.job.alive():
            messagebox.showinfo("실행 중", f"'{self.st.get('job')}' 작업이 아직 실행 중입니다. 끝나거나 중지한 뒤 실행하세요.")
            return False
        srv = self.st.get("server") or {}
        if need_server and self.st.get("ready") != "준비 완료":
            if not messagebox.askyesno("서버 확인", f"테스트 대상 서버 '{srv.get('이름')}'가 아직 준비되지 않았습니다 ({self.st.get('ready')}).\n"
                                                   "그래도 실행할까요? (응답 없음으로 대부분 실패합니다)"):
                return False
        args = [sys.executable, "-m", "metatest", cmd, "-c", str(self.cfg_path())]
        if cmd != "burst":
            args += ["-x", self.db.path]
        else:
            args += ["--db", self.db.path]
        if srv.get("이름"):
            args += ["--server", srv["이름"]]
        if self.st.get("group") and cmd != "burst":
            args += ["--group", self.st.get("group")]
        elif cmd != "burst" and len(self.db.group_names()) > 1 and not messagebox.askyesno(
                "그룹 확인", "테스트 그룹이 '(모든 그룹)'입니다. 모든 그룹의 데이터를 한꺼번에 실행할까요?\n"
                            "(한 그룹만 하려면 '아니요'를 누르고 화면 위쪽 '테스트 그룹'에서 고르세요)"):
            return False
        args += list(extra)
        self.db.con.commit()
        self.log("GUI", "실행: " + " ".join(f'"{a}"' if " " in a else a for a in args[1:]))
        self.job_t0 = time.time()
        self.job_summary = ""
        name = JOB_NAMES.get(cmd, cmd)

        def done(p, code):
            def fin():
                self.job = None
                self.st.set("job", None)
                self.refresh_summary()
                self.results_refresh()
                if self.pages["data"].winfo_ismapped():
                    self.data_load()
                self.log("GUI", f"{name} 끝 ({time.time() - self.job_t0:.0f}초, 코드 {code})")
                if on_done:
                    on_done(code)
            self.ui(fin)
        self.job = Proc(cmd, args, ROOT, self.out_q, done)
        self.st.set("job", name)
        return True

    def stop_job(self):
        if self.job and self.job.alive():
            self.log("GUI", "작업 중지 요청 (단계마다 저장되므로 끝난 부분 결과는 남습니다)")
            self.bg(self.job.stop)

    def _watch_job_line(self, src, line):
        if not self.job or src != self.job.name:
            return
        if "→ 구간" in line or re.search(r"→ [\d.]+TPS", line) or "합계:" in line or "이중 처리" in line:
            self.job_summary = line.strip()
            if hasattr(self, "wiz_live"):
                self.wiz_live.configure(text=self.job_summary)

    # ================================================================== 🏠 단계별 진행 (마법사)
    def _page_wizard(self, p):
        self.page_title(p, "단계별 진행", "순서대로 따라 하면 테스트가 끝납니다. 각 단계에서 큰 파란 버튼 하나만 누르면 됩니다. "
                                         "단계를 건너뛰거나 다시 해도 됩니다.", "start")
        box = ttk.Frame(p)
        box.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(box)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 16))
        self.wiz_steps = [
            ("서버 준비", "테스트할 상대 서버를 켭니다."),
            ("테스트 데이터 확인", "무엇을 테스트할지(인터페이스·케이스) 확인합니다."),
            ("자동 만들기", "케이스·성능 시나리오·장애복구 시나리오를 만듭니다. (선택)"),
            ("기능 테스트", "한 건씩 보내서 정해진 대로 응답하는지 봅니다."),
            ("성능 테스트", "거래를 많이 보내서 속도·처리량을 잽니다."),
            ("장애·복구 테스트", "고장을 일부러 내고, 거래를 잃거나 두 번 처리하지 않는지 봅니다."),
            ("결과 정리", "실패한 것과 결함(문제)을 정리하고 보고서를 냅니다."),
        ]
        self.wiz_btns = []
        for i, (t, _) in enumerate(self.wiz_steps):
            b = tk.Label(left, text="", anchor="w", font=(self.fam, 12, "bold"), padx=12, pady=10, width=22, cursor="hand2",
                         bg="#eceff1")
            b.pack(fill=tk.X, pady=2)
            b.bind("<Button-1>", lambda e, i=i: self.wiz_go(i))
            self.wiz_btns.append(b)
        right = ttk.Frame(box)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.wiz_head = ttk.Label(right, text="", style="Title.TLabel")
        self.wiz_head.pack(anchor="w")
        self.wiz_what = ttk.Label(right, text="", style="Desc.TLabel", wraplength=780, justify=tk.LEFT)
        self.wiz_what.pack(anchor="w", pady=(6, 10))
        nav = ttk.Frame(right)
        nav.pack(fill=tk.X, side=tk.BOTTOM, pady=(8, 0))
        self.wiz_live = tk.Label(right, text="", fg=COLORS["primary_d"], font=(self.fam, 11), anchor="w", justify=tk.LEFT, wraplength=780)
        self.wiz_live.pack(fill=tk.X, pady=4, side=tk.BOTTOM)
        self.wiz_body = ttk.Frame(right)
        self.wiz_body.pack(fill=tk.BOTH, expand=True)
        self.wiz_prev = ttk.Button(nav, text="◀ 이전 단계", command=lambda: self.wiz_go(self.wiz_i - 1))
        self.wiz_prev.pack(side=tk.LEFT)
        self.wiz_next = ttk.Button(nav, text="다음 단계 ▶", style="Primary.TButton", command=lambda: self.wiz_go(self.wiz_i + 1))
        self.wiz_next.pack(side=tk.RIGHT)
        self.wiz_i = int(self.s.get("wiz_step", 0))
        self.wiz_go(self.wiz_i)

    def wiz_done(self):
        s, ready = self.st.get("summary") or {}, self.st.get("ready")
        runs = {r["작업"] for r in self.db.runs(200, self.st.get("group"))}
        return [ready == "준비 완료", s.get("케이스", 0) > 0, bool(runs & {"generate", "all"}),
                s.get("성공", 0) + s.get("실패", 0) > 0, s.get("성능 적합", 0) + s.get("성능 부적합", 0) > 0,
                s.get("장애복구 적합", 0) + s.get("장애복구 부적합", 0) > 0,
                s.get("성공", 0) + s.get("실패", 0) > 0 and s.get("열린 결함", 0) == 0]

    def wiz_go(self, i):
        i = max(0, min(len(self.wiz_steps) - 1, i))
        self.wiz_i = self.s["wiz_step"] = i
        self.wiz_live.configure(text="")
        self._wiz_refresh(rebuild=True)

    def _wiz_refresh(self, rebuild=False):
        if not hasattr(self, "wiz_btns"):
            return
        done = self.wiz_done()
        for k, b in enumerate(self.wiz_btns):
            mark = "✔" if done[k] else ("▶" if k == self.wiz_i else "○")
            b.configure(text=f" {mark}  {k + 1}. {self.wiz_steps[k][0]}",
                        bg=COLORS["primary"] if k == self.wiz_i else ("#e8f5e9" if done[k] else "#eceff1"),
                        fg="white" if k == self.wiz_i else (COLORS["good_d"] if done[k] else COLORS["ink"]))
        t, what = self.wiz_steps[self.wiz_i]
        self.wiz_head.configure(text=f"{self.wiz_i + 1}단계. {t}" + ("   ✔ 완료" if done[self.wiz_i] else ""))
        self.wiz_what.configure(text=what)
        self.wiz_prev.configure(state=tk.NORMAL if self.wiz_i > 0 else tk.DISABLED)
        self.wiz_next.configure(state=tk.NORMAL if self.wiz_i < len(self.wiz_steps) - 1 else tk.DISABLED)
        if rebuild or getattr(self, "_wiz_built", None) != self.wiz_i:
            for w in self.wiz_body.winfo_children():
                w.destroy()
            self.wiz_dyn = {}
            [self._wz_server, self._wz_data, self._wz_generate, self._wz_functional, self._wz_perf, self._wz_dr,
             self._wz_wrapup][self.wiz_i](self.wiz_body)
            self._wiz_built = self.wiz_i
        upd = self.wiz_dyn.get("update")
        if upd:
            upd()

    def _wz_info(self, parent, lines):
        f = ttk.LabelFrame(parent, text="알아 두기", style="Card.TLabelframe")
        f.pack(fill=tk.X, pady=(12, 0))
        ttk.Label(f, text="\n".join("· " + x for x in lines), justify=tk.LEFT, wraplength=760).pack(anchor="w")

    def _wz_status(self, parent):
        lb = tk.Label(parent, text="", font=(self.fam, 13, "bold"), anchor="w", justify=tk.LEFT)
        lb.pack(fill=tk.X, pady=(12, 0))
        return lb

    def _wz_job_buttons(self, parent, cmd, label, extra_fn=lambda: (), need_server=True):
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(row, text=label, style="Big.Primary.TButton",
                   command=lambda: self.run_job(cmd, extra_fn(), need_server)).pack(side=tk.LEFT)
        ttk.Button(row, text="■ 중지", style="Danger.TButton", command=self.stop_job).pack(side=tk.LEFT, padx=10)
        return row

    def _wz_server(self, p):
        srv = self.st.get("server") or {}
        ttk.Label(p, text=f"지금 대상 서버:  {srv.get('이름', '(없음)')}   ({srv.get('종류', '')}, {srv.get('호스트', '')})",
                  font=(self.fam, 12, "bold")).pack(anchor="w")
        ttk.Label(p, text="다른 서버로 바꾸려면 화면 위쪽 '테스트 대상 서버'에서 고르세요. 새 서버는 '서버' 메뉴에서 등록합니다.",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 10))
        row = ttk.Frame(p)
        row.pack(fill=tk.X)
        can_start = srv.get("종류") in DB.SERVER_KINDS[:3]
        b = ttk.Button(row, text="▶ 서버 켜기", style="Big.Primary.TButton", command=self.start_server)
        b.pack(side=tk.LEFT)
        if not can_start:
            b.configure(state=tk.DISABLED)
            ttk.Label(row, text="  외부 서버는 담당자가 켜 둡니다. 아래 상태만 확인하세요.", style="Hint.TLabel").pack(side=tk.LEFT)
        ttk.Button(row, text="■ 서버 끄기", style="Danger.TButton", command=self.stop_server).pack(side=tk.LEFT, padx=10)
        st = self._wz_status(p)
        ports = ttk.Frame(p)
        ports.pack(fill=tk.X, pady=6)

        def update():
            r = self.st.get("ready")
            st.configure(text={"준비 완료": "✔ 서버 준비 완료. '다음 단계'로 가세요.", "꺼짐": "서버가 꺼져 있습니다. '서버 켜기'를 누르세요.",
                               }.get(r, f"⏳ {r} … (켜는 데 10~30초 걸립니다)"),
                         fg=COLORS["good"] if r == "준비 완료" else COLORS["warn"])
            for w in ports.winfo_children():
                w.destroy()
            for name, (up, _) in (self.st.get("ports") or {}).items():
                tk.Label(ports, text=f" {name} {'열림' if up else '닫힘'} ", bg=COLORS["good"] if up else COLORS["off"], fg="white",
                         font=(self.fam, 10, "bold")).pack(side=tk.LEFT, padx=3)
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["처음이면 '샘플 서버 (내 PC)'로 연습하세요. Java 21이 필요합니다. 없으면 '파이썬 모의 서버'를 고르세요.",
                          "켜지는 동안의 메시지는 아래 '실행 출력 보기'에서 볼 수 있습니다."])

    def _wz_data(self, p):
        st = self._wz_status(p)
        row = ttk.Frame(p)
        row.pack(fill=tk.X, pady=8)
        ttk.Button(row, text="표 열어 보기", style="Big.Primary.TButton", command=lambda: self.open_table(DB.SHEET_CASES)).pack(side=tk.LEFT)
        ttk.Button(row, text="데이터 탑재·그룹 관리", command=lambda: self.show_page("groups")).pack(side=tk.LEFT, padx=10)
        ttk.Button(row, text="엑셀에서 가져오기", command=self.excel_import).pack(side=tk.LEFT)

        def update():
            s = self.st.get("summary") or {}
            g = self.st.get("group") or "모든 그룹"
            if not s.get("케이스"):
                st.configure(text=f"[{g}] 테스트 데이터가 없습니다. '데이터 탑재·그룹 관리'에서 샘플 서버 연습 데이터나 카드사 데이터를 탑재하세요.",
                             fg=COLORS["warn"])
                return
            st.configure(text=f"[{g}] 인터페이스 {s.get('인터페이스', 0)}개, 테스트 케이스 {s.get('케이스', 0)}건, "
                              f"성능 시나리오 {s.get('성능', 0)}개, 장애·복구 시나리오 {s.get('장애복구', 0)}개가 있습니다.",
                         fg=COLORS["good"])
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["테스트 그룹 = 데이터 묶음입니다. 화면 위쪽 '테스트 그룹'에서 고른 그룹으로 테스트가 실행됩니다. 처음이면 '샘플 서버 연습' 그룹을 탑재해 쓰세요.",
                          "테스트 케이스 한 줄 = 확인할 상황 하나입니다. '요청 데이터'(보낼 값)와 '기대 응답코드'(받아야 할 결과)가 있어야 자동으로 돕니다.",
                          "엑셀로 관리하던 내용이 있으면 '엑셀에서 가져오기'로 한 번에 넣을 수 있습니다.",
                          "표에서 줄을 두 번 누르면 고칠 수 있고, 각 칸 아래에 무엇을 적는지 설명이 나옵니다."])

    def _wz_generate(self, p):
        st = self._wz_status(p)
        v_c, v_p, v_d = tk.BooleanVar(value=True), tk.BooleanVar(value=True), tk.BooleanVar(value=True)

        def extra():
            what = [k for k, v in (("cases", v_c), ("perf", v_p), ("dr", v_d)) if v.get()]
            return ["--what", ",".join(what or ["cases"])]
        self._wz_job_buttons(p, "generate", "자동 만들기", extra, need_server=False)
        opt = ttk.Frame(p)
        opt.pack(fill=tk.X, pady=6)
        ttk.Checkbutton(opt, text="테스트 케이스 – 케이스가 하나도 없는 인터페이스만 (구분·연계 방식별 표준 케이스)", variable=v_c).pack(anchor="w")
        ttk.Checkbutton(opt, text="성능 시나리오 – 기준선·평시·피크·단계 증가·스트레스·내구 등 (연계 종류에 맞게)", variable=v_p).pack(anchor="w")
        ttk.Checkbutton(opt, text="장애·복구 시나리오 – 회선 단절·무응답·프로세스 종료·큐 장애·DB 장애 등 (연계 종류에 맞게)", variable=v_d).pack(anchor="w")
        ttk.Button(p, text="? 무엇을 기준으로 만드나요", command=lambda: self.show_help("criteria")).pack(anchor="w", pady=(2, 0))

        def update():
            s = self.st.get("summary") or {}
            st.configure(text=f"지금 케이스 {s.get('케이스', 0)}건, 성능 시나리오 {s.get('성능', 0)}개, 장애·복구 시나리오 {s.get('장애복구', 0)}개.",
                         fg=COLORS["ink"])
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["인터페이스 목록(구분 FEP/EAI, 연계 방식 동기/비동기/배치)을 보고 만듭니다. 이미 있는 것은 건드리지 않으니 여러 번 눌러도 됩니다.",
                          "성능 시나리오의 부하는 '목표 TPS 대비 %'로 들어가고, 판정 기준은 성능 표 위쪽 기준값을 씁니다.",
                          "만든 뒤 '테스트 데이터'에서 고치거나 지울 수 있습니다. 필요 없으면 이 단계는 건너뛰어도 됩니다."])

    def _wz_functional(self, p):
        st = self._wz_status(p)
        v_pending = tk.BooleanVar(value=False)
        v_only = tk.StringVar()

        def extra():
            e = []
            if v_pending.get():
                e.append("--pending")
            if v_only.get().strip():
                e += ["--only", v_only.get().strip()]
            return e
        self._wz_job_buttons(p, "functional", "기능 테스트 시작", extra)
        opt = ttk.Frame(p)
        opt.pack(fill=tk.X, pady=6)
        tip(ttk.Checkbutton(opt, text="실패했거나 아직 안 한 것만 다시", variable=v_pending), "결함을 고친 뒤 다시 확인(재검증)할 때 씁니다").pack(side=tk.LEFT)
        a = ttk.Frame(opt)
        ttk.Label(a, text="   특정 케이스만").pack(side=tk.LEFT)
        tip(ttk.Entry(a, textvariable=v_only, width=28), "예) TC-FEP-001,TC-FEP-003").pack(side=tk.LEFT, padx=4)
        self.advanced(a, side=tk.LEFT)
        a.pack(side=tk.LEFT) if self.st.get("mode") == "고급" else None
        btns = ttk.Frame(p)
        btns.pack(fill=tk.X, pady=4)
        ttk.Button(btns, text="실패한 케이스 보기", command=lambda: self.open_table(DB.SHEET_CASES, "실패")).pack(side=tk.LEFT)
        ttk.Button(btns, text="결함 목록 보기", command=lambda: self.open_table(DB.SHEET_DEFECTS)).pack(side=tk.LEFT, padx=8)

        def update():
            s = self.st.get("summary") or {}
            if s.get("성공", 0) + s.get("실패", 0) == 0:
                st.configure(text="아직 실행하지 않았습니다.", fg=COLORS["muted"])
            else:
                st.configure(text=f"✔ 성공 {s['성공']}건    ✖ 실패 {s['실패']}건    – 아직 안 함 {s['미수행']}건",
                             fg=COLORS["bad"] if s["실패"] else COLORS["good"])
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["실패한 케이스는 '결함 관리'에 자동으로 등록됩니다.",
                          "실패 원인은 '결과·로그'에서 거래번호로 전문 로그를 찾아 확인합니다.",
                          "연습용 샘플에는 일부러 실패하는 케이스(샘플 서버 연습 그룹의 TC-SMP-X99)가 하나 있습니다."])

    def _wz_perf(self, p):
        st = self._wz_status(p)
        v_quick = tk.StringVar(value="quick")

        def extra():
            return ["--scale", "0.005" if v_quick.get() == "quick" else "1"]
        self._wz_job_buttons(p, "performance", "성능 테스트 시작", extra)
        opt = ttk.Frame(p)
        opt.pack(fill=tk.X, pady=6)
        ttk.Radiobutton(opt, text="빠른 점검 (시나리오마다 몇 초, 돌아가는지만 확인)", value="quick", variable=v_quick).pack(anchor="w")
        ttk.Radiobutton(opt, text="실제 측정 (표에 적힌 시간 그대로, 수십 분 이상)", value="full", variable=v_quick).pack(anchor="w")
        b = ttk.Frame(p)
        b.pack(fill=tk.X, pady=4)
        tip(ttk.Button(b, text="🧭 쉬운 설정으로 시나리오 만들기", style="Primary.TButton", command=lambda: self.perf_wizard()),
            "① 무엇을(인터페이스 1개/여러 개 섞기) ② 얼마나 ③ 얼마 동안 ④ 기준을 차례로 고릅니다. 기준선·목표·조금씩 늘리기 같은 템플릿도 있음"
            ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(b, text="성능 시나리오·기준값 보기", command=lambda: self.open_table(DB.SHEET_PERF)).pack(side=tk.LEFT)
        ttk.Button(b, text="JMeter·k6 스크립트 만들기", command=self.export_load).pack(side=tk.LEFT, padx=8)
        ttk.Button(b, text="📂 스크립트 폴더 열기", command=lambda: self.open_path(LOAD_DIR)).pack(side=tk.LEFT)

        def update():
            s = self.st.get("summary") or {}
            n = s.get("성능 적합", 0) + s.get("성능 부적합", 0)
            st.configure(text=f"시나리오 {s.get('성능', 0)}개 중 측정 {n}개: 적합 {s.get('성능 적합', 0)}, 부적합 {s.get('성능 부적합', 0)}"
                         if n else "아직 실행하지 않았습니다.",
                         fg=COLORS["bad"] if s.get("성능 부적합") else (COLORS["good"] if n else COLORS["muted"]))
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["TPS = 1초에 처리하는 거래 수. 기준값(목표 TPS·응답시간·오류율)은 '성능 시나리오' 표 위쪽에서 바꿉니다.",
                          "샘플의 PT-08은 일부러 서버를 느리게 만들어 '부적합'이 나오는 연습용입니다."])

    def _wz_dr(self, p):
        st = self._wz_status(p)
        self._wz_job_buttons(p, "failover", "장애·복구 테스트 시작")
        b = ttk.Frame(p)
        b.pack(fill=tk.X, pady=8)
        ttk.Button(b, text="장애·복구 시나리오 보기", command=lambda: self.open_table(DB.SHEET_DR)).pack(side=tk.LEFT)

        def update():
            s = self.st.get("summary") or {}
            n = s.get("장애복구 적합", 0) + s.get("장애복구 부적합", 0)
            st.configure(text=f"시나리오 {s.get('장애복구', 0)}개 중 측정 {n}개: 적합 {s.get('장애복구 적합', 0)}, 부적합 {s.get('장애복구 부적합', 0)}"
                         if n else "아직 실행하지 않았습니다.",
                         fg=COLORS["bad"] if s.get("장애복구 부적합") else (COLORS["good"] if n else COLORS["muted"]))
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["거래를 보내는 도중에 고장을 내고, 고친 뒤 보낸 거래와 서버 기록(원장)을 하나씩 맞춰 봅니다(대사).",
                          "불명·중복·유실이 모두 0이고 대사가 '일치'면 적합입니다.",
                          "어떤 고장을 낼지는 설정 파일의 failover.scenarios에 적혀 있습니다. 시나리오 하나에 20초쯤 걸립니다."])

    def _wz_wrapup(self, p):
        st = self._wz_status(p)
        row = ttk.Frame(p)
        row.pack(fill=tk.X, pady=8)
        ttk.Button(row, text="결함 목록 보기", style="Big.Primary.TButton", command=lambda: self.open_table(DB.SHEET_DEFECTS)).pack(side=tk.LEFT)
        ttk.Button(row, text="실행 보고서 보기", command=lambda: self.show_page("results")).pack(side=tk.LEFT, padx=10)
        ttk.Button(row, text="엑셀로 내보내기", command=self.excel_export).pack(side=tk.LEFT)

        def update():
            s = self.st.get("summary") or {}
            st.configure(text=f"케이스 성공 {s.get('성공', 0)} / 실패 {s.get('실패', 0)} / 안 함 {s.get('미수행', 0)}\n"
                              f"성능 적합 {s.get('성능 적합', 0)} / 부적합 {s.get('성능 부적합', 0)}    "
                              f"장애·복구 적합 {s.get('장애복구 적합', 0)} / 부적합 {s.get('장애복구 부적합', 0)}\n"
                              f"결함 {s.get('결함', 0)}건 중 아직 열린 것 {s.get('열린 결함', 0)}건",
                         fg=COLORS["bad"] if s.get("열린 결함") else COLORS["good"])
        self.wiz_dyn["update"] = update
        self._wz_info(p, ["결함은 '등록 → 조치중 → 수정완료' 순서로 상태를 바꿉니다. 개발자가 고쳤다고 하면 상태를 '수정완료'로 바꾸고,",
                          "4단계 기능 테스트를 '실패했거나 아직 안 한 것만 다시'로 돌리면 통과한 결함은 자동으로 '종료'됩니다.",
                          "'엑셀로 내보내기'는 보고·공유용입니다. 원본은 테스트 DB에 있습니다."])

    # ================================================================== 📋 테스트 데이터
    def _page_data(self, p):
        self.page_title(p, "테스트 데이터", "엑셀 탭과 같은 표 5개를 보고 고칩니다. 줄을 두 번 누르면 고치고, 표 위 버튼으로 추가·복사·삭제합니다. "
                                         "바꾼 내용은 바로 테스트 DB에 저장됩니다.", "tab_data")
        seg = ttk.Frame(p)
        seg.pack(fill=tk.X)
        self.v_sheet = tk.StringVar(value=DB.SHEET_CASES)
        for sh in DB.SHEET_ORDER:
            ttk.Radiobutton(seg, text=FRIENDLY[sh], value=sh, variable=self.v_sheet, style="Toolbutton",
                            command=self.data_load).pack(side=tk.LEFT, padx=(0, 4))
        self.data_help = ttk.Label(p, text="", style="Hint.TLabel", wraplength=1000)
        self.data_help.pack(fill=tk.X, pady=(6, 4))
        self.set_box = ttk.LabelFrame(p, text="기준값 (판정에 쓰임)", style="Card.TLabelframe")
        tools = ttk.Frame(p)
        tools.pack(fill=tk.X, pady=(0, 6))
        self.tools = tools
        ttk.Label(tools, text="찾기").pack(side=tk.LEFT)
        self.v_filter = tk.StringVar()
        e = ttk.Entry(tools, textvariable=self.v_filter, width=24)
        e.pack(side=tk.LEFT, padx=4)
        e.bind("<KeyRelease>", lambda ev: self.data_load(keep_scroll=True))
        tip(e, "아무 칸에나 이 글자가 들어 있는 줄만 보여 줍니다. 예) 실패, IF-FEP-003")
        self.lbl_count = ttk.Label(tools, text="", style="Hint.TLabel")
        self.lbl_count.pack(side=tk.LEFT, padx=8)
        for txt, fn, style in (("엑셀로 내보내기", self.excel_export, "TButton"), ("엑셀에서 가져오기", self.excel_import, "TButton")):
            ttk.Button(tools, text=txt, command=fn, style=style).pack(side=tk.RIGHT, padx=(6, 0))
        self.advanced(ttk.Button(tools, text="다른 DB 파일 열기", command=self.db_open_other), side=tk.RIGHT, padx=(6, 0))
        btn = ttk.Frame(p)                       # 버튼은 표 위에 둔다 (작은 화면에서도 보이도록)
        btn.pack(fill=tk.X, pady=(0, 6))
        tip(ttk.Button(btn, text="▶ 실행", style="Primary.TButton", command=self.data_run),
            "고른 줄을 바로 테스트합니다. 케이스 = 기능 테스트, 인터페이스 = 그 인터페이스의 케이스 전부, "
            "성능·장애 시나리오 = 그 시나리오, 결함 = 연결된 케이스 재실행. 결과는 같은 줄에 바로 반영됩니다").pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(btn, text="＋ 추가", style="Primary.TButton", command=self.data_add).pack(side=tk.LEFT)
        ttk.Button(btn, text="✎ 고치기", command=self.data_edit).pack(side=tk.LEFT, padx=6)
        ttk.Button(btn, text="⧉ 복사", command=self.data_copy).pack(side=tk.LEFT)
        ttk.Button(btn, text="🗑 삭제", style="Danger.TButton", command=self.data_delete).pack(side=tk.LEFT, padx=6)
        tip(ttk.Button(btn, text="⇄ 그룹 이동", command=self.data_move), "선택한 줄을 다른 테스트 그룹으로 옮깁니다").pack(side=tk.LEFT)
        tip(ttk.Button(btn, text="🔗 주소·방식", command=self.data_fill_http),
            "고른 인터페이스의 엔드포인트와 HTTP 메서드를 한꺼번에 채웁니다 (TCP가 아닌 인터페이스는 꼭 있어야 실행)").pack(side=tk.LEFT, padx=(6, 0))
        tip(ttk.Button(btn, text="🖥 서버 지정", command=self.data_assign_server),
            "인터페이스 목록에서 고른 인터페이스(여러 개 가능)를 보낼 서버를 정합니다. 비우면 기본 서버").pack(side=tk.LEFT, padx=(6, 0))
        self.btn_wizard = tip(ttk.Button(btn, text="🧭 쉬운 설정", style="Primary.TButton", command=self.data_perf_wizard),
                              "성능 시나리오를 쉬운 화면에서 만들거나 고칩니다 (고른 줄이 있으면 그 줄을 고침)")
        self.sel_send = ttk.Button(btn, text="✉ 1건 보내 보기", command=self.data_try_case)
        self.sel_send.pack(side=tk.LEFT, padx=6)
        self.legend = ttk.Label(p, text="줄 색: 초록 = 성공·적합·종료, 빨강 = 실패·부적합, 주황 = 아직 안 함·처리 중", style="Hint.TLabel")
        self.legend.pack(side=tk.BOTTOM, anchor="e")
        self.grid_data = Grid(p, self.fam, height=8)
        self.grid_data.pack(fill=tk.BOTH, expand=True)
        self.grid_data.tree.bind("<Double-1>", lambda e: self.data_edit())
        self.grid_data.tree.bind("<Delete>", lambda e: self.data_delete())

    def open_table(self, sheet, filt=""):
        self.v_sheet.set(sheet)
        self.v_filter.set(filt)
        self.show_page("data")

    def data_load(self, keep_scroll=False):
        sheet = self.v_sheet.get()
        self.data_help.configure(text=SHEET_HELP.get(sheet, ""))
        grp = self.st.get("group")
        cols, rows = self.db.rows(sheet, group=grp)
        cols = [c for c in cols if c != DB.GROUP_COL] + ([DB.GROUP_COL] if grp is None else [])
        f = self.v_filter.get().strip().lower()
        if f:
            rows = [r for r in rows if any(f in str(v).lower() for k, v in r.items() if k != "_row" and v is not None)]
        widths = {"TC ID": 130, "인터페이스 ID": 110, "테스트 내용": 260, "요청 데이터": 240, "실제 결과": 240, "결함 내용": 300,
                  "관찰 내용·병목": 300, "관찰 내용": 300, "인터페이스명": 160, "엔드포인트": 170, "HTTP 메서드": 90,
                  "부하 방식": 160, "실행 구분": 260}
        tagger = row_tag
        self.data_help.configure(foreground=COLORS["muted"])
        if sheet == DB.SHEET_IFS:                    # 엔드포인트·방식은 연계 방식 옆에 보이게
            mv = [c for c in ("엔드포인트", "HTTP 메서드") if c in cols]
            if mv and "연계 방식" in cols:
                rest = [c for c in cols if c not in mv]
                k = rest.index("연계 방식") + 1
                cols = rest[:k] + mv + rest[k:]
        if sheet == DB.SHEET_PERF:                   # 예전 DB에 새로 붙은 열도 정해진 순서로 (실행 구분은 판정 옆)
            order = DB.SHEETS[DB.SHEET_PERF][1]
            cols = [c for c in order if c in cols] + [c for c in cols if c not in order]
        if sheet == DB.SHEET_IFS:                    # HTTP인데 엔드포인트·방식이 빈 줄은 빨갛게
            miss = self._http_missing_ids(rows)
            if miss:
                self.data_help.configure(foreground=COLORS["bad"])
                self.data_help.configure(text=f"⛔ TCP가 아닌데 엔드포인트·HTTP 메서드가 빈 인터페이스 {len(miss)}개(빨간 줄)는 실행되지 않습니다. "
                                              "줄을 고르고 [🔗 주소·방식]으로 한꺼번에 채우세요.  " + SHEET_HELP.get(sheet, ""))

            tagger = (lambda r, miss=miss: "bad" if str(r.get("인터페이스 ID") or "").strip() in miss else row_tag(r))  # noqa: E731
        self.grid_data.load(cols, rows, widths, tagger)
        total = self.db.count(sheet, group=grp)
        self.lbl_count.configure(text=f"[{grp or '모든 그룹'}] {len(rows)}줄 표시 / 전체 {total}줄")
        if sheet == DB.SHEET_CASES:
            self.sel_send.pack(side=tk.LEFT, padx=6)
        else:
            self.sel_send.pack_forget()
        if sheet == DB.SHEET_PERF:
            self.btn_wizard.pack(side=tk.LEFT, padx=6)
        else:
            self.btn_wizard.pack_forget()
        self._settings_box(sheet)

    def _settings_box(self, sheet):
        for w in self.set_box.winfo_children():
            w.destroy()
        grp = self.st.get("group")
        items = self.db.settings(sheet, grp)
        if not items:
            self.set_box.pack_forget()
            return
        self.set_box.configure(text=f"기준값 – {grp} 그룹 (판정에 쓰임)" if grp else "기준값 – 기본값 (그룹별 값이 없을 때 쓰임)")
        self.set_box.pack(fill=tk.X, pady=(0, 6), before=self.tools)
        for i, (k, v) in enumerate(items):
            ttk.Label(self.set_box, text=k).grid(row=i // 3, column=(i % 3) * 2, sticky="e", padx=(10, 4), pady=2)
            var = tk.StringVar(value="" if v is None else str(v))
            ent = ttk.Entry(self.set_box, textvariable=var, width=18)
            ent.grid(row=i // 3, column=(i % 3) * 2 + 1, sticky="w")
            ent.bind("<FocusOut>", lambda e, k=k, var=var: self._save_setting(sheet, k, var.get()))
            ent.bind("<Return>", lambda e, k=k, var=var: self._save_setting(sheet, k, var.get()))

    def _save_setting(self, sheet, k, v):
        grp = self.st.get("group")
        old = dict(self.db.settings(sheet, grp)).get(k)
        val = DB.num(v, v) if v.strip() else None
        if isinstance(val, float) and val.is_integer():
            val = int(val)
        if str(old) != str(val):
            self.db.set_setting(sheet, k, val, group=grp)
            self.refresh_summary()
            self.data_load(keep_scroll=True)
            self.log("GUI", f"기준값 저장: {FRIENDLY[sheet]} {k} = {val}")

    def _readonly_cols(self, sheet):
        return set(DB.SHEETS[sheet][2])

    def _check_row(self, sheet, vals, rowid):
        key = DB.SHEETS[sheet][0]
        if not vals.get(key):
            return f"'{key}'는 꼭 채워야 합니다"
        if self.db.key_exists(sheet, vals[key], rowid, vals.get(DB.GROUP_COL) or self.st.get("group") or DB.DEFAULT_GROUP):
            return f"'{vals[key]}'는 이 그룹에 이미 있는 {key}입니다"
        if vals.get("요청 데이터"):
            try:
                json.loads(vals["요청 데이터"])
            except ValueError as e:
                return f"요청 데이터가 JSON 형식이 아닙니다: {e}  예) {{\"amount\": 10000}}"
        if sheet == DB.SHEET_IFS and vals.get("인터페이스 ID") and self._http_proto(str(vals["인터페이스 ID"]).strip()) != "tcp":
            miss = [c for c in ("엔드포인트", "HTTP 메서드") if not str(vals.get(c) or "").strip()]
            if miss and str(vals.get("확인 상태") or "") != "제외":
                return (f"TCP가 아닌(HTTP) 인터페이스는 {'·'.join(miss)}을(를) 꼭 채워야 합니다. 예) 엔드포인트 /api/members, "
                        "HTTP 메서드 POST  (테스트하지 않을 인터페이스면 확인 상태를 '제외'로)")
        name = str(vals.get("대상 서버") or "").strip()
        if sheet == DB.SHEET_IFS and name and not self.db.server(name):
            return f"'{name}' 서버가 등록되어 있지 않습니다. 🖥 서버 화면에서 먼저 등록하거나 칸을 비우세요 (비우면 기본 서버)"
        return None

    def _dialog(self, sheet, rowid, values, title):
        cols = [DB.GROUP_COL] + [c for c in self.db.columns(sheet) if c != DB.GROUP_COL]
        values = dict(values)
        values.setdefault(DB.GROUP_COL, self.st.get("group") or DB.DEFAULT_GROUP)
        from metatest.gui_common import CHOICES
        CHOICES["대상 서버"] = [""] + [x["이름"] for x in self.db.servers()]

        def save(vals):
            vals[DB.GROUP_COL] = vals.get(DB.GROUP_COL) or self.st.get("group") or DB.DEFAULT_GROUP
            err = self._check_row(sheet, vals, rowid)
            if err:
                return err
            for c in self._readonly_cols(sheet):
                vals.pop(c, None)
            self.db.save_row(sheet, rowid, vals)
            if sheet == DB.SHEET_IFS:
                self._refresh_if_servers()
            self.refresh_summary()
            self._fill_group_combo()
            self.data_load()
            return None
        extra = {"요청 데이터": ("📝 입력 에디터 (JSON·XML·전문)", self._case_editor)} if sheet == DB.SHEET_CASES else None
        RowDialog(self, title, cols, values, save, readonly=self._readonly_cols(sheet), fam=self.fam, extra_buttons=extra)

    def perf_wizard(self, rowid=None):
        from metatest.perf_wizard import PerfWizard
        PerfWizard(self, rowid, self.db.get_row(DB.SHEET_PERF, rowid) if rowid else None)

    def data_perf_wizard(self):
        sel = self.grid_data.selected()
        self.perf_wizard(sel[0] if sel else None)

    def run_perf_ids(self, ids, scale):
        """성능 시나리오 몇 개를 바로 실행하고 끝나면 표를 다시 읽는다 (쉬운 설정 화면에서 씀)."""
        def after(code):
            if self.v_sheet.get() == DB.SHEET_PERF:
                self.data_load(keep_scroll=True)
        self.log("GUI", f"성능 시나리오 실행: {', '.join(ids)}" + (" (빠른 점검)" if scale < 1 else " (실제 측정)"))
        self.run_job("performance", ["--only", ",".join(ids)] + (["--scale", str(scale)] if scale != 1 else []), on_done=after)

    def data_add(self):
        sheet = self.v_sheet.get()
        if sheet == DB.SHEET_PERF:                   # 성능 시나리오는 쉬운 설정 화면으로
            self.perf_wizard()
            return
        key = DB.SHEETS[sheet][0]
        init = {key: self._next_id(sheet)}
        if sheet == DB.SHEET_CASES:
            init.update({"테스트 단계": "연계", "수행 결과": "미수행", "시나리오 유형": "정상", "기대 응답코드": "00"})
        if sheet == DB.SHEET_DEFECTS:
            init.update({"상태": "등록", "등록일": dt.date.today().isoformat(), "등급": "보통"})
        if sheet == DB.SHEET_IFS:
            init.update({"요청 형식": "JSON", "응답 형식": "JSON", "요청 구조": "단건", "응답 구조": "단건", "연계 방식": "동기", "확인 상태": "가정"})
        self._dialog(sheet, None, init, f"{FRIENDLY[sheet]} – 새 줄")

    def _next_id(self, sheet):
        key = DB.SHEETS[sheet][0]
        ids = [str(r[key]) for r in self.db.rows(sheet, group=self.st.get("group"))[1] if r.get(key)]
        if not ids:
            return {"인터페이스목록": "IF-FEP-001", "테스트케이스": "TC-001", "결함관리대장": f"DEF-{dt.date.today():%Y%m%d}-001",
                    "성능테스트": "PT-01", "장애복구테스트": "DR-01"}[sheet]
        last = ids[-1]
        m = re.search(r"(\d+)(\D*)$", last)
        if not m:
            return last + "-2"
        n = str(int(m.group(1)) + 1).zfill(len(m.group(1)))
        cand = last[:m.start(1)] + n + m.group(2)
        return cand if cand not in ids else cand + "-1"

    def data_edit(self):
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("고치기", "고칠 줄을 먼저 누르세요.")
            return
        sheet = self.v_sheet.get()
        if sheet == DB.SHEET_PERF:
            self.perf_wizard(sel[0])
            return
        self._dialog(sheet, sel[0], self.db.get_row(sheet, sel[0]), f"{FRIENDLY[sheet]} – 고치기")

    def data_copy(self):
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("복사", "복사할 줄을 먼저 누르세요.")
            return
        sheet = self.v_sheet.get()
        vals = self.db.get_row(sheet, sel[0])
        vals[DB.SHEETS[sheet][0]] = self._next_id(sheet)
        for c in ("수행 결과", "실제 결과", "결함 ID", "수행자", "수행일", "측정 TPS", "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대",
                  "판정", "대사 결과", "장애 시점 거래 수", "상태 확정 건수", "상태 불명 건수", "중복 처리 건수", "유실 건수", "절체·복구 시간 (초)"):
            if c in vals:
                vals[c] = "미수행" if c == "수행 결과" else None
        self._dialog(sheet, None, vals, f"{FRIENDLY[sheet]} – 복사해서 추가")

    def data_delete(self):
        sel = self.grid_data.selected()
        if not sel:
            return
        sheet = self.v_sheet.get()
        if messagebox.askyesno("삭제", f"{FRIENDLY[sheet]}에서 {len(sel)}줄을 지울까요?\n(지우기 전에 DB 백업을 만듭니다)"):
            b = self.db.backup()
            self.db.delete_rows(sheet, sel)
            self.log("GUI", f"{len(sel)}줄 삭제, 백업: {b}")
            self.refresh_summary()
            self.data_load()

    def data_try_case(self):
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("1건 보내기", "보낼 케이스 줄을 먼저 누르세요.")
            return
        r = self.db.get_row(DB.SHEET_CASES, sel[0])
        try:
            data = json.loads(r.get("요청 데이터") or "{}")
        except ValueError:
            data = {}
        self.v_if.set(str(r.get("인터페이스 ID") or ""))
        self.show_page("single")
        self._single_reload(prefill={k: v for k, v in data.items() if not k.startswith("_")})
        self.single_verdict.configure(text=f"{r.get('TC ID')}: 기대 응답코드 {r.get('기대 응답코드') or '00'}", fg=COLORS["primary_d"])

    def excel_import(self):
        p = filedialog.askopenfilename(title="가져올 엑셀 파일", filetypes=[("엑셀", "*.xlsx")], initialdir=str(ROOT / "samples"))
        if not p:
            return
        from tkinter import simpledialog
        group = simpledialog.askstring("가져올 그룹", "엑셀 내용을 넣을 테스트 그룹 이름 (없으면 새로 만듦):", parent=self,
                                       initialvalue=self.st.get("group") or Path(p).stem)
        if not group:
            return
        merge = messagebox.askyesnocancel("가져오기 방식", f"'{group}' 그룹의 기존 데이터를 지우고 엑셀 내용으로 바꿀까요?\n\n"
                                                    "예 = 바꾸기 (그 그룹 내용은 백업 후 지움)\n아니요 = 합치기 (같은 ID만 엑셀 값으로 고침)")
        if merge is None:
            return
        b = self.db.backup()
        try:
            n = self.db.import_excel(p, replace=merge, log=lambda m: self.log("가져오기", m), group=group.strip())
        except Exception as e:
            messagebox.showerror("가져오기 실패", f"{type(e).__name__}: {e}")
            return
        self.log("GUI", f"엑셀 가져오기 완료 (백업 {b}): {n}")
        self.st.set("group", group.strip())
        self.refresh_summary()
        self.data_load()
        messagebox.showinfo("가져오기 완료", "\n".join(f"{FRIENDLY[k]}: {v}줄" for k, v in n.items()))

    def excel_export(self):
        p = filedialog.asksaveasfilename(title="엑셀로 내보내기", defaultextension=".xlsx", filetypes=[("엑셀", "*.xlsx")],
                                         initialfile=f"테스트결과_{self.st.get('group') or '전체'}_{dt.date.today():%Y%m%d}.xlsx",
                                         initialdir=str(ROOT))
        if not p:
            return
        try:
            self.db.export_excel(p, self.st.get("group"))
        except Exception as e:
            messagebox.showerror("내보내기 실패", f"{type(e).__name__}: {e}\n(같은 파일이 Excel에 열려 있으면 닫고 다시 하세요)")
            return
        self.log("GUI", f"엑셀 저장: {p}")
        if messagebox.askyesno("내보내기 완료", f"저장했습니다:\n{p}\n\n지금 열어 볼까요?"):
            self.open_path(p)

    def data_move(self):
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("그룹 옮기기", "옮길 줄을 먼저 누르세요 (Ctrl·Shift로 여러 줄 선택).")
            return
        from tkinter import simpledialog
        names = self.db.group_names()
        g = simpledialog.askstring("다른 그룹으로", f"옮길 그룹 이름 (없으면 새로 만듦)\n있는 그룹: {', '.join(names)}", parent=self)
        if not g:
            return
        self.db.move_rows(self.v_sheet.get(), sel, g.strip())
        self.log("GUI", f"{len(sel)}줄을 '{g.strip()}' 그룹으로 옮김")
        self._fill_group_combo()
        self.refresh_summary()
        self.data_load()

    def _http_proto(self, if_id, cfg=None):
        from metatest.config import interface_conf
        try:
            return str(interface_conf(cfg or self.load_cfg(), if_id or "default").get("protocol", "tcp")).lower()
        except Exception:
            return "tcp"

    def _http_missing_ids(self, rows):
        """인터페이스 목록 줄 중 TCP가 아닌데 엔드포인트나 HTTP 메서드가 빈 인터페이스 ID 집합."""
        try:
            cfg = self.load_cfg()
        except Exception:
            return set()
        out = set()
        for r in rows:
            iid = str(r.get("인터페이스 ID") or "").strip()
            if iid and self._http_proto(iid, cfg) != "tcp" and not (str(r.get("엔드포인트") or "").strip()
                                                                   and str(r.get("HTTP 메서드") or "").strip()):
                out.add(iid)
        return out

    def data_fill_http(self):
        """고른 인터페이스의 엔드포인트·HTTP 메서드를 한꺼번에 채운다. {IF_ID} = 그 줄의 인터페이스 ID."""
        if self.v_sheet.get() != DB.SHEET_IFS:
            if messagebox.askyesno("주소·방식", "엔드포인트·HTTP 메서드는 '인터페이스 목록' 표에서 채웁니다. 그 표로 갈까요?"):
                self.open_table(DB.SHEET_IFS)
            return
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("주소·방식", "채울 인터페이스 줄을 먼저 고르세요 (Ctrl·Shift로 여러 줄, Ctrl+A로 전체).")
            return
        win = tk.Toplevel(self)
        win.title("엔드포인트·HTTP 메서드 한꺼번에 채우기")
        win.transient(self)
        ttk.Label(win, text=f"고른 인터페이스 {len(sel)}개").pack(anchor="w", padx=14, pady=(14, 4))
        f = ttk.Frame(win)
        f.pack(fill=tk.X, padx=14)
        ttk.Label(f, text="엔드포인트").grid(row=0, column=0, sticky="w")
        v_ep = tk.StringVar(value="/if/{IF_ID}")
        ttk.Entry(f, textvariable=v_ep, width=40).grid(row=0, column=1, padx=6, pady=2)
        ttk.Label(f, text="HTTP 메서드").grid(row=1, column=0, sticky="w")
        v_m = tk.StringVar(value="POST")
        ttk.Combobox(f, textvariable=v_m, values=["POST", "GET", "PUT", "PATCH", "DELETE"], state="readonly", width=10).grid(row=1, column=1, sticky="w", padx=6)
        v_over = tk.BooleanVar(value=False)
        ttk.Checkbutton(win, text="이미 채워진 칸도 덮어쓰기", variable=v_over).pack(anchor="w", padx=14, pady=(6, 0))
        ttk.Label(win, text="{IF_ID}는 각 줄의 인터페이스 ID로 바뀝니다. 예) /if/{IF_ID} → /if/IF-EAI-001\n"
                            "TCP(전문) 인터페이스는 이 칸을 쓰지 않습니다.", style="Hint.TLabel").pack(anchor="w", padx=14, pady=6)

        def ok():
            n = self.db.fill_endpoints(self.st.get("group"), v_ep.get().strip(), v_m.get().strip().upper(), rowids=set(sel),
                                       overwrite=v_over.get())
            self.log("GUI", f"엔드포인트·HTTP 메서드 채움: {n}줄")
            win.destroy()
            self.data_load(keep_scroll=True)
            self._single_reload()
        b = ttk.Frame(win)
        b.pack(fill=tk.X, padx=14, pady=(4, 14))
        ttk.Button(b, text="채우기", style="Primary.TButton", command=ok).pack(side=tk.RIGHT)
        ttk.Button(b, text="취소", command=win.destroy).pack(side=tk.RIGHT, padx=6)
        win.grab_set()

    def data_run(self):
        """테스트 데이터 화면에서 고른 줄을 바로 실행. 끝나면 같은 줄을 다시 골라 결과를 보여 준다."""
        sheet = self.v_sheet.get()
        sel = self.grid_data.selected()
        shown = [int(i) for i in self.grid_data.tree.get_children()]
        if not sel:
            if not shown:
                messagebox.showinfo("실행", "실행할 줄이 없습니다.")
                return
            if not messagebox.askyesno("실행", f"고른 줄이 없습니다. 지금 표에 보이는 {len(shown)}줄을 모두 실행할까요?\n"
                                              "(몇 줄만 하려면 '아니요'를 누르고 줄을 고르세요. Ctrl·Shift로 여러 줄)"):
                return
            sel = shown
        rows = [self.db.get_row(sheet, r) for r in sel]
        grp = self.st.get("group")
        extra, cmd = [], "functional"
        if sheet == DB.SHEET_CASES:
            ids = [str(r.get("TC ID")) for r in rows if r.get("TC ID")]
        elif sheet == DB.SHEET_IFS:
            ifs = {str(r.get("인터페이스 ID")) for r in rows}
            ids = [str(c.get("TC ID")) for c in self.db.rows(DB.SHEET_CASES, group=grp)[1] if str(c.get("인터페이스 ID")) in ifs]
            if not ids:
                messagebox.showinfo("실행", "고른 인터페이스에 테스트 케이스가 없습니다. 🏠 단계별 진행 → 자동 만들기로 케이스를 먼저 만드세요.")
                return
        elif sheet == DB.SHEET_DEFECTS:
            ids = sorted({str(r.get("TC ID")) for r in rows if r.get("TC ID")})
            if not ids:
                messagebox.showinfo("실행", "고른 결함에 연결된 케이스(TC ID)가 없습니다.")
                return
        elif sheet in (DB.SHEET_PERF, DB.SHEET_DR):
            ids = [str(r.get("시나리오 ID")) for r in rows if r.get("시나리오 ID")]
            cmd = "performance" if sheet == DB.SHEET_PERF else "failover"
            if cmd == "performance":
                ans = messagebox.askyesnocancel("성능 시나리오 실행", f"{', '.join(ids)}\n\n"
                                                "예 = 빠른 점검 (설계 시간의 1%만, 몇십 초)\n아니요 = 실제 측정 (설계 시간 그대로, 오래 걸림)")
                if ans is None:
                    return
                if ans:
                    extra += ["--scale", "0.01"]
            elif not messagebox.askyesno("장애·복구 시나리오 실행", f"{', '.join(ids)}\n\n실제로 장애를 일으킵니다 (시나리오마다 약 1분). 실행할까요?"):
                return
        else:
            return
        if cmd == "functional":                       # 엔드포인트·방식 없는 HTTP 인터페이스 케이스는 '실행 불가'로 남음
            cases = {str(c.get("TC ID")): str(c.get("인터페이스 ID") or "") for c in self.db.rows(DB.SHEET_CASES, group=grp)[1]}
            miss = self._http_missing_ids(self.db.rows(DB.SHEET_IFS, group=grp)[1])
            known = {str(r.get("인터페이스 ID") or "").strip() for r in self.db.rows(DB.SHEET_IFS, group=grp)[1]}
            cfg = self.load_cfg()
            miss |= {cases.get(i, "") for i in ids if cases.get(i) and cases.get(i) not in known and self._http_proto(cases.get(i), cfg) != "tcp"}
            bad = [i for i in ids if cases.get(i) in miss]
            if bad:
                names = sorted({cases[i] for i in bad})
                if len(bad) == len(ids):
                    messagebox.showwarning("실행 불가", f"고른 케이스 {len(ids)}건 모두 실행할 수 없습니다.\n\n"
                                           f"엔드포인트·HTTP 메서드가 빈 HTTP 인터페이스: {', '.join(names)}\n\n"
                                           "인터페이스 목록에서 채운 뒤 다시 실행하세요 ([🔗 주소·방식] 버튼).")
                    return
                if not messagebox.askyesno("일부 실행 불가", f"{len(bad)}건은 엔드포인트·HTTP 메서드가 빈 인터페이스({', '.join(names)})라 "
                                                         f"보내지 않고 '실행 불가'로 표시됩니다.\n나머지 {len(ids) - len(bad)}건을 실행할까요?"):
                    return
        keep = list(sel)

        def after(code):
            if self.v_sheet.get() == sheet:
                self.data_load(keep_scroll=True)
                have = set(self.grid_data.tree.get_children())
                pick = [str(r) for r in keep if str(r) in have]
                if pick:
                    self.grid_data.tree.selection_set(pick)
                    self.grid_data.tree.see(pick[0])
            if sheet in (DB.SHEET_CASES, DB.SHEET_IFS, DB.SHEET_DEFECTS):
                rs = [r for r in self.db.rows(DB.SHEET_CASES, group=grp)[1] if str(r.get("TC ID")) in set(ids)]
                ok = sum(1 for r in rs if r.get("수행 결과") == "성공")
                bad = sum(1 for r in rs if r.get("수행 결과") == "실패")
                self.log("GUI", f"바로 실행 결과: 케이스 {len(rs)}건 중 성공 {ok}, 실패 {bad}" + (" (실패는 결함 화면에 자동 등록)" if bad else ""))
        what = f"{len(ids)}건 ({', '.join(ids[:5])}{' 외' if len(ids) > 5 else ''})"
        self.log("GUI", f"테스트 데이터 화면에서 바로 실행: {JOB_NAMES.get(cmd, cmd)} {what}")
        self.run_job(cmd, ["--only", ",".join(ids)] + extra, on_done=after)

    def data_assign_server(self):
        """인터페이스 목록에서 고른 줄들의 '대상 서버'를 한꺼번에 바꾼다."""
        if self.v_sheet.get() != DB.SHEET_IFS:
            if messagebox.askyesno("서버 지정", "서버 지정은 '인터페이스 목록' 표에서 합니다. 그 표로 갈까요?"):
                self.open_table(DB.SHEET_IFS)
            return
        sel = self.grid_data.selected()
        if not sel:
            messagebox.showinfo("서버 지정", "서버를 정할 인터페이스를 먼저 누르세요 (Ctrl·Shift로 여러 줄, Ctrl+A로 전체).")
            return
        default = "(기본 서버 = 위에서 고른 서버)"
        names = [default] + [x["이름"] for x in self.db.servers()]
        win = tk.Toplevel(self)
        win.title("인터페이스별 서버 지정")
        win.transient(self)
        ttk.Label(win, text=f"고른 인터페이스 {len(sel)}개를 보낼 서버").pack(anchor="w", padx=14, pady=(14, 4))
        v = tk.StringVar(value=names[0])
        ttk.Combobox(win, textvariable=v, values=names, state="readonly", width=40).pack(padx=14, fill=tk.X)
        ttk.Label(win, text="기본 서버로 두면 상태 표시줄의 서버로 보냅니다. 서버는 🖥 서버 화면에서 등록합니다.",
                  style="Hint.TLabel", wraplength=360).pack(anchor="w", padx=14, pady=6)

        def ok():
            name = "" if v.get() == default else v.get()
            n = self.db.set_interface_server(sel, name)
            self.log("GUI", f"인터페이스 {n}개 → 대상 서버: {name or '기본 서버'}")
            win.destroy()
            self._refresh_if_servers()
            self.data_load(keep_scroll=True)
            self._single_reload()
        b = ttk.Frame(win)
        b.pack(fill=tk.X, padx=14, pady=(4, 14))
        ttk.Button(b, text="지정", style="Primary.TButton", command=ok).pack(side=tk.RIGHT)
        ttk.Button(b, text="취소", command=win.destroy).pack(side=tk.RIGHT, padx=6)
        win.grab_set()

    def _refresh_if_servers(self):
        """상태 표시줄용: 기본 서버 말고 인터페이스별로 쓰는 서버 목록 (포트 점검 대상)."""
        if not self.db:
            self._if_srv_snapshot = {}
            return
        g = self.st.get("group")
        m = self.db.interface_servers(g) if g else self.db.interface_servers()
        cur = (self.st.get("server") or {}).get("이름")
        out = {}
        for iid, name in m.items():
            if name != cur:
                out.setdefault(name, {"srv": self.db.server(name), "ifs": []})["ifs"].append(iid)
        self._if_srv_snapshot = out

    def db_open_other(self):
        p = filedialog.askopenfilename(title="테스트 DB 열기 (없는 이름을 쓰면 새로 만듦)", filetypes=[("테스트 DB", "*.db")], initialdir=str(ROOT))
        if p:
            self._open_db(p)
            self._fill_group_combo()
            self.st.set("server", (self.db.servers() or [None])[0])
            self._fill_server_combo()
            self.refresh_summary()
            self.data_load()

    # ================================================================== 🖥 서버
    # ------------------------------------------------------------------ 테스트 그룹 페이지
    def _page_groups(self, p):
        self.page_title(p, "테스트 그룹", "데이터를 묶음(그룹)으로 나눠 관리합니다. 고른 그룹의 데이터로만 표를 보고 테스트를 실행합니다.", "tab_groups")
        b = ttk.Frame(p)
        b.pack(fill=tk.X, pady=(0, 6))
        ttk.Button(b, text="✔ 이 그룹으로 작업", style="Primary.TButton", command=self.grp_use).pack(side=tk.LEFT)
        ttk.Button(b, text="＋ 새 그룹", command=self.grp_new).pack(side=tk.LEFT, padx=6)
        ttk.Button(b, text="✎ 이름·설명 바꾸기", command=self.grp_rename).pack(side=tk.LEFT)
        ttk.Button(b, text="🗑 그룹 삭제", style="Danger.TButton", command=self.grp_delete).pack(side=tk.LEFT, padx=6)
        ttk.Button(b, text="엑셀로 내보내기", command=lambda: (self.grp_use(quiet=True), self.excel_export())).pack(side=tk.RIGHT)
        ttk.Button(b, text="엑셀에서 가져오기", command=self.excel_import).pack(side=tk.RIGHT, padx=6)

        bottom = ttk.Frame(p)
        bottom.pack(fill=tk.X, side=tk.BOTTOM, pady=(8, 0))
        load = ttk.LabelFrame(bottom, text="데이터 탑재 – 위 표에서 고른 그룹에 넣습니다 (안 고르면 새 그룹을 만들어 넣음)", style="Card.TLabelframe")
        load.pack(fill=tk.X)
        for key, info in DS.DATASETS.items():
            r = ttk.Frame(load)
            r.pack(fill=tk.X, pady=3)
            ttk.Button(r, text="⬇ 탑재", style="Good.TButton", width=8,
                       command=lambda k=key: self.grp_load_dataset(k)).pack(side=tk.LEFT, anchor="n")
            t = ttk.Frame(r)
            t.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
            ttk.Label(t, text=f"{info['제목']}  (새 그룹으로 넣을 때 기본 이름: '{info['그룹']}')", font=(self.fam, 11, "bold")).pack(anchor="w")
            ttk.Label(t, text=info["설명"], style="Hint.TLabel", wraplength=900, justify=tk.LEFT).pack(anchor="w")
        danger = ttk.LabelFrame(bottom, text="데이터 전체 삭제 – 지우기 전에 DB를 자동 백업합니다", style="Card.TLabelframe")
        danger.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(danger, text="지금 그룹 데이터 모두 삭제", style="Danger.TButton",
                   command=lambda: self.grp_clear(all_=False)).pack(side=tk.LEFT)
        ttk.Button(danger, text="모든 그룹 데이터 전체 삭제", style="Danger.TButton",
                   command=lambda: self.grp_clear(all_=True)).pack(side=tk.LEFT, padx=8)
        ttk.Label(danger, text="서버 목록과 기본 기준값은 남습니다. 백업 파일로 되돌릴 수 있습니다.", style="Hint.TLabel").pack(side=tk.LEFT)

        self.grid_grp = Grid(p, self.fam, height=6)
        self.grid_grp.pack(fill=tk.BOTH, expand=True)
        self.grid_grp.tree.bind("<Double-1>", lambda e: self.grp_use())

    def groups_load(self):
        rows = self.db.groups()
        cur = self.st.get("group")
        for i, r in enumerate(rows, 1):
            r["_row"] = i
            r["선택"] = "◀ 작업 중" if r["이름"] == cur else ""
        self._grp_rows = {r["_row"]: r for r in rows}
        self.grid_grp.load(["선택", "이름", "인터페이스", "케이스", "성공", "실패", "성능", "장애복구", "열린 결함", "만든날", "설명"], rows,
                           {"선택": 80, "이름": 200, "만든날": 95, "설명": 420, "열린 결함": 80},
                           lambda r: "ok" if r["선택"] else "")

    def _grp_sel(self):
        sel = self.grid_grp.selected()
        if not sel:
            messagebox.showinfo("테스트 그룹", "표에서 그룹을 먼저 누르세요.")
            return None
        return self._grp_rows[sel[0]]["이름"]

    def grp_use(self, quiet=False):
        sel = self.grid_grp.selected()
        if not sel:
            if not quiet:
                messagebox.showinfo("테스트 그룹", "표에서 그룹을 먼저 누르세요.")
            return
        self.st.set("group", self._grp_rows[sel[0]]["이름"])

    def grp_new(self):
        from tkinter import simpledialog
        name = simpledialog.askstring("새 그룹", "그룹 이름 (예: 2차 통합테스트, 카드 승인 회귀)", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.db.group_names():
            messagebox.showwarning("새 그룹", f"'{name}' 그룹이 이미 있습니다.")
            return
        desc = simpledialog.askstring("새 그룹", "설명 (비워도 됨)", parent=self) or None
        self.db.create_group(name, desc)
        self.st.set("group", name)
        self.groups_load()

    def grp_rename(self):
        g = self._grp_sel()
        if not g:
            return
        from tkinter import simpledialog
        new = simpledialog.askstring("이름 바꾸기", "새 이름", initialvalue=g, parent=self)
        if not new or not new.strip():
            return
        old_desc = next((r["설명"] for r in self._grp_rows.values() if r["이름"] == g), "") or ""
        desc = simpledialog.askstring("설명 바꾸기", "설명", initialvalue=old_desc, parent=self)
        try:
            self.db.rename_group(g, new.strip(), desc)
        except ValueError as e:
            messagebox.showwarning("이름 바꾸기", str(e))
            return
        if self.st.get("group") == g:
            self.st.set("group", new.strip())
        else:
            self._fill_group_combo()
            self.groups_load()

    def grp_delete(self):
        g = self._grp_sel()
        if not g:
            return
        if not messagebox.askyesno("그룹 삭제", f"'{g}' 그룹과 그 안의 데이터(케이스·결함·시나리오·기준값)를 모두 지울까요?\n"
                                             "지우기 전에 DB를 백업합니다.", icon="warning"):
            return
        b = self.db.backup()
        self.db.delete_group(g)
        self.log("GUI", f"그룹 '{g}' 삭제 (백업 {b})")
        if self.st.get("group") == g:
            self.st.set("group", None)
        else:
            self._after_data_change()

    def grp_load_dataset(self, key):
        """준비된 데이터를 테스트 그룹 화면 표에서 고른 그룹에 넣는다. 안 골랐으면 새 그룹. 데이터가 있으면 바꾸기/합치기를 고름."""
        info = DS.DATASETS[key]
        sel = self.grid_grp.selected()
        picked = self._grp_rows[sel[0]]["이름"] if sel else self.st.get("group")   # 표에서 고른 그룹, 없으면 지금 작업 중인 그룹
        win = tk.Toplevel(self)
        win.title("데이터 탑재")
        win.transient(self)
        ttk.Label(win, text=f"'{info['제목']}' 탑재", font=(self.fam, 12, "bold")).pack(anchor="w", padx=14, pady=(14, 6))
        v_where = tk.StringVar(value="picked" if picked else "new")
        v_name = tk.StringVar(value=info["그룹"] if info["그룹"] not in self.db.group_names() else f"{info['그룹']} 2")
        v_mode = tk.StringVar(value="replace")
        box = ttk.Frame(win)
        box.pack(fill=tk.X, padx=14)
        rb1 = ttk.Radiobutton(box, text=f"고른 그룹 '{picked}'에 넣기" + ("" if sel else " (지금 작업 중인 그룹)") if picked else "고른 그룹 없음 (위 표에서 그룹을 먼저 누르면 그 그룹에 넣음)",
                              variable=v_where, value="picked", state="normal" if picked else "disabled")
        rb1.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(box, text="새 그룹 만들어 넣기:", variable=v_where, value="new").grid(row=1, column=0, sticky="w")
        ttk.Entry(box, textvariable=v_name, width=30).grid(row=1, column=1, sticky="w", padx=6, pady=2)
        mode_box = ttk.LabelFrame(win, text="그 그룹에 이미 데이터가 있으면", padding=6)
        mode_box.pack(fill=tk.X, padx=14, pady=8)
        ttk.Radiobutton(mode_box, text="바꾸기 – 그 그룹의 기존 데이터를 지우고 새 데이터로 (DB는 먼저 백업)",
                        variable=v_mode, value="replace").pack(anchor="w")
        ttk.Radiobutton(mode_box, text="합치기 – 기존 데이터는 두고, 같은 ID는 새 값으로 고치고 없는 ID는 추가",
                        variable=v_mode, value="merge").pack(anchor="w")
        info_lbl = ttk.Label(win, text="", style="Hint.TLabel", wraplength=520)
        info_lbl.pack(anchor="w", padx=14)

        def target():
            return picked if v_where.get() == "picked" else v_name.get().strip()

        def refresh(*_):
            g = target()
            if g and g in self.db.group_names():
                sm = self.db.summary(g)
                info_lbl.configure(text=f"'{g}' 그룹 지금 내용: 인터페이스 {sm['인터페이스']}개, 케이스 {sm['케이스']}건, "
                                        f"성능 {sm['성능']}개, 장애·복구 {sm['장애복구']}개")
            else:
                info_lbl.configure(text=f"'{g}' 그룹을 새로 만듭니다." if g else "새 그룹 이름을 적으세요.")
        v_where.trace_add("write", refresh)
        v_name.trace_add("write", refresh)
        refresh()

        def ok():
            g = target()
            if not g:
                messagebox.showwarning("데이터 탑재", "넣을 그룹 이름을 적으세요.", parent=win)
                return
            replace = v_mode.get() == "replace"
            has = g in self.db.group_names() and any(self.db.summary(g).values())
            if has and replace and not messagebox.askyesno(
                    "데이터 탑재", f"'{g}' 그룹의 기존 데이터를 지우고 '{info['제목']}'으로 바꿉니다.\n(지우기 전에 DB를 백업합니다) 계속할까요?",
                    icon="warning", parent=win):
                return
            win.destroy()
            b = self.db.backup()
            try:
                DS.load_dataset(self.db, key, group=g, replace=replace, log=lambda m: self.log("탑재", m))
            except Exception as e:
                messagebox.showerror("데이터 탑재", f"탑재하지 못했습니다: {e}")
                return
            self.log("GUI", f"데이터 탑재 완료 → 그룹 '{g}' ({'바꾸기' if replace else '합치기'}, 백업 {b})")
            self.st.set("group", g)
            self.groups_load()
            sm = self.db.summary(g)
            messagebox.showinfo("데이터 탑재", f"'{g}' 그룹에 넣었습니다 ({'바꾸기' if replace else '합치기'}).\n"
                                           f"인터페이스 {sm['인터페이스']}개, 케이스 {sm['케이스']}건, "
                                           f"성능 {sm['성능']}개, 장애·복구 {sm['장애복구']}개\n\n이제 이 그룹으로 작업합니다.")
        b = ttk.Frame(win)
        b.pack(fill=tk.X, padx=14, pady=(6, 14))
        ttk.Button(b, text="⬇ 탑재", style="Good.TButton", command=ok).pack(side=tk.RIGHT)
        ttk.Button(b, text="취소", command=win.destroy).pack(side=tk.RIGHT, padx=6)
        win.grab_set()

    def grp_clear(self, all_):
        g = self.st.get("group")
        if not all_ and not g:
            messagebox.showinfo("삭제", "위쪽 '테스트 그룹'에서 지울 그룹을 먼저 고르세요.\n모두 지우려면 '모든 그룹 데이터 전체 삭제'를 누르세요.")
            return
        what = "모든 그룹의 테스트 데이터(표 5개·그룹·실행 이력)" if all_ else f"'{g}' 그룹의 데이터 전부"
        from tkinter import simpledialog
        typed = simpledialog.askstring("데이터 삭제 확인", f"{what}를 지웁니다.\n지우기 전에 DB를 자동 백업합니다.\n\n"
                                                      "정말 지우려면 아래에 삭제 라고 입력하세요.", parent=self)
        if (typed or "").strip() != "삭제":
            if typed is not None:
                messagebox.showinfo("삭제", "'삭제'가 입력되지 않아 취소했습니다.")
            return
        b = self.db.backup()
        n = self.db.clear_data(None if all_ else g)
        self.log("GUI", f"데이터 삭제: {what}, {n}줄 (백업 {b})")
        messagebox.showinfo("삭제 완료", f"{n}줄을 지웠습니다.\n되돌리려면 백업 파일을 'DB 열기'로 여세요:\n{b}")
        if all_ or self.st.get("group") not in self.db.group_names():
            self.st.set("group", None)
        self._after_data_change()

    def _after_data_change(self):
        self._fill_group_combo()
        self.refresh_summary()
        self.groups_load()
        self.results_refresh()

    def _page_server(self, p):
        self.page_title(p, "서버", "테스트할 상대 서버를 등록·선택하고 켜고 끕니다. 위쪽 '테스트 대상 서버'에서 고른 서버로 모든 테스트가 갑니다.", "tab_server")
        nb = ttk.Notebook(p)
        nb.pack(fill=tk.BOTH, expand=True)
        self.srv_nb = nb
        p = ttk.Frame(nb, padding=10)
        adv_tab = ttk.Frame(nb, padding=10)
        nb.add(p, text="서버 목록·상태")
        nb.add(adv_tab, text="장애 만들기·동시 발사 (고급)")
        self.srv_adv_tab = adv_tab
        top = ttk.Frame(p)
        top.pack(fill=tk.X)
        self.grid_srv = Grid(top, self.fam, height=5)
        self.grid_srv.pack(fill=tk.X)
        self.grid_srv.tree.bind("<Double-1>", lambda e: self.srv_edit())
        b = ttk.Frame(p)
        b.pack(fill=tk.X, pady=6)
        ttk.Button(b, text="이 서버로 테스트", style="Primary.TButton", command=self.srv_use).pack(side=tk.LEFT)
        ttk.Button(b, text="＋ 서버 등록", command=self.srv_add).pack(side=tk.LEFT, padx=6)
        ttk.Button(b, text="✎ 고치기", command=self.srv_edit).pack(side=tk.LEFT)
        ttk.Button(b, text="🗑 삭제", command=self.srv_delete).pack(side=tk.LEFT, padx=6)

        cur = ttk.LabelFrame(p, text="지금 대상 서버", style="Card.TLabelframe")
        cur.pack(fill=tk.X, pady=6)
        row = ttk.Frame(cur)
        row.pack(fill=tk.X)
        self.lbl_cur_srv = ttk.Label(row, text="", font=(self.fam, 12, "bold"))
        self.lbl_cur_srv.pack(side=tk.LEFT)
        ttk.Button(row, text="■ 끄기", style="Danger.TButton", command=self.stop_server).pack(side=tk.RIGHT)
        ttk.Button(row, text="▶ 켜기", style="Good.TButton", command=self.start_server).pack(side=tk.RIGHT, padx=6)
        tip(ttk.Button(row, text="🔄 새 버전으로 다시 켜기", command=self.restart_server),
            "샘플 서버를 새 jar로 바꿔 다시 켭니다: 더 새 sample-fep-server.jar를 찾아 복사 → 떠 있는 예전 서버 끄기 → 다시 켜기 (내 PC·도커)"
            ).pack(side=tk.RIGHT)
        self.advanced(ttk.Button(row, text="도커 로그", command=lambda: self.run_cmd("docker", ["docker", "compose", "logs", "--tail", "100"], SERVER_DIR)),
                      side=tk.RIGHT)
        self.advanced(ttk.Button(row, text="jar 빌드", command=lambda: self.run_cmd("maven", ["mvn.cmd" if WIN else "mvn", "-B", "package", "-DskipTests"], SERVER_DIR)),
                      side=tk.RIGHT, padx=6)
        self.port_grid = ttk.Frame(cur)
        self.port_grid.pack(fill=tk.X, pady=(8, 0))
        self.port_rows = {}
        for i, (col, name, _, desc) in enumerate(PORT_ROLES):
            ttk.Label(self.port_grid, text=name, width=11, font=(self.fam, 11, "bold")).grid(row=i, column=0, sticky="w")
            pl = ttk.Label(self.port_grid, text="", width=7)
            pl.grid(row=i, column=1, sticky="w")
            lb = tk.Label(self.port_grid, text="", width=7, bg=COLORS["off"], fg="white", font=(self.fam, 10, "bold"))
            lb.grid(row=i, column=2, padx=6, pady=1)
            ttk.Label(self.port_grid, text=desc, style="Hint.TLabel", width=28).grid(row=i, column=3, sticky="w")
            info = ttk.Label(self.port_grid, text="")
            info.grid(row=i, column=4, sticky="w")
            self.port_rows[name] = (pl, lb, info)
        self.st.on("ports", lambda k, v: self._show_ports())

        p = adv_tab
        fault = ttk.LabelFrame(p, text="장애 일부러 만들기 – 연습이 끝나면 NORMAL을 꼭 누르세요", style="Card.TLabelframe")
        fault.pack(fill=tk.X, pady=6)
        self.v_delay = tk.StringVar(value="3000")
        for col, (title, role, cmds) in enumerate((("FEP 쪽", "관리 포트", FEP_CMDS), ("가상 기관 쪽", "기관 관리 포트", INST_CMDS))):
            lf = ttk.Frame(fault)
            lf.grid(row=0, column=col, sticky="nw", padx=(0, 30))
            ttk.Label(lf, text=title, font=(self.fam, 11, "bold")).grid(row=0, column=0, columnspan=4, sticky="w")
            for i, c in enumerate(cmds + ["DELAY"]):
                style = "Good.TButton" if c == "NORMAL" else ("Danger.TButton" if c in ("BUGDUP", "RACEDUP") else "TButton")
                bt = ttk.Button(lf, text=c, width=11, style=style,
                                command=(lambda c=c, r=role: self.admin(r, c)) if c != "DELAY" else
                                (lambda r=role: self.admin(r, f"DELAY {self.v_delay.get()}")))
                bt.grid(row=1 + i // 3, column=i % 3, padx=2, pady=2, sticky="w")
                tip(bt, CMD_HELP.get(c, "입력한 ms만큼 응답을 늦게 줌 = 상대가 느려짐"))
        d = ttk.Frame(fault)
        d.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(d, text="DELAY 시간(ms)").pack(side=tk.LEFT)
        ttk.Entry(d, textvariable=self.v_delay, width=7).pack(side=tk.LEFT, padx=4)
        self.fault_result = tk.Label(d, text="", fg=COLORS["primary_d"], font=(self.fam, 11, "bold"))
        self.fault_result.pack(side=tk.LEFT, padx=12)
        burst = ttk.LabelFrame(p, text="같은 거래 동시 발사 – 같은 거래번호로 N건을 한순간에 보내 이중 승인을 찾음", style="Card.TLabelframe")
        burst.pack(fill=tk.X, pady=6)
        self.v_bif, self.v_bn, self.v_bdata = tk.StringVar(value="IF-FEP-001"), tk.StringVar(value="30"), tk.StringVar(value='{"amount": 10000}')
        for lbl, var, w in (("인터페이스", self.v_bif, 12), ("건수", self.v_bn, 4), ("요청 데이터", self.v_bdata, 22)):
            ttk.Label(burst, text=lbl).pack(side=tk.LEFT)
            ttk.Entry(burst, textvariable=var, width=w).pack(side=tk.LEFT, padx=(4, 10))
        ttk.Button(burst, text="발사", style="Primary.TButton", command=self.run_burst).pack(side=tk.LEFT)
        ttk.Label(burst, text="  예) FEP RACEDUP을 누른 뒤 발사 → 원장이 여러 건 = 결함", style="Hint.TLabel").pack(side=tk.LEFT)

    def srv_list_load(self):
        rows = self.db.servers()
        cur = (self.st.get("server") or {}).get("이름")
        for r in rows:
            r["선택"] = "◀ 대상" if r["이름"] == cur else ""
        self.grid_srv.load(["선택"] + DB.SERVER_COLS[:8] + ["설정 파일"], rows,
                           {"선택": 60, "이름": 170, "종류": 170, "호스트": 110, "설정 파일": 220}, lambda r: "ok" if r["선택"] else "")
        self._show_ports()

    def _srv_dialog(self, rowid, vals):
        def save(v):
            if not v.get("이름"):
                return "이름을 채우세요"
            if any(s["이름"] == v["이름"] and s["_row"] != rowid for s in self.db.servers()):
                return "같은 이름의 서버가 있습니다"
            if v.get("종류") not in DB.SERVER_KINDS:
                return "종류를 목록에서 고르세요"
            for k in DB.DEFAULT_PORTS:
                if v.get(k) and not str(v[k]).isdigit():
                    return f"{k}는 숫자여야 합니다"
            if not (ROOT / (v.get("설정 파일") or "")).exists() and not Path(v.get("설정 파일") or "").exists():
                return "설정 파일을 찾을 수 없습니다 (예: config.sample-server.yaml)"
            old = self.db.save_server(rowid, v)
            cur = self.st.get("server") or {}
            if rowid is not None and cur.get("_row") == rowid:
                self.st.set("server", next(s for s in self.db.servers() if s["_row"] == old))
            self._fill_server_combo()
            self.srv_list_load()
            return None
        helps = {"종류": " / ".join(DB.SERVER_KINDS), "호스트": "서버 PC 주소. 이 PC면 127.0.0.1",
                 "FEP 포트": "TCP 전문을 받는 포트", "관리 포트": "장애 주입 명령 포트 (없으면 비움)", "HTTP 포트": "EAI·원장 조회 HTTP 포트",
                 "기관 포트": "가상 기관 포트 (없으면 비움)", "기관 관리 포트": "가상 기관 장애 주입 포트 (없으면 비움)",
                 "설정 파일": "전문 형식·인터페이스·장애 시나리오가 적힌 파일. 설정 파일 안의 127.0.0.1과 기본 포트가 위 값으로 바뀌어 쓰입니다"}
        from metatest import gui_common as G
        RowDialog(self, "서버", DB.SERVER_COLS, vals, save, fam=self.fam, help_map={**G.COL_HELP, **helps})

    def srv_add(self):
        self._srv_dialog(None, {"이름": "새 서버", "종류": DB.SERVER_KINDS[3], "호스트": "10.0.0.1", **DB.DEFAULT_PORTS,
                                "설정 파일": "config.sample-server.yaml"})

    def srv_edit(self):
        sel = self.grid_srv.selected()
        if sel:
            self._srv_dialog(sel[0], next(s for s in self.db.servers() if s["_row"] == sel[0]))

    def srv_delete(self):
        sel = self.grid_srv.selected()
        if sel and messagebox.askyesno("삭제", "선택한 서버를 목록에서 지울까요? (서버 자체는 그대로입니다)"):
            self.db.delete_server(sel[0])
            if (self.st.get("server") or {}).get("_row") == sel[0]:
                self.st.set("server", (self.db.servers() or [None])[0])
            self._fill_server_combo()
            self.srv_list_load()

    def srv_use(self):
        sel = self.grid_srv.selected()
        if sel:
            self.select_server(next(s["이름"] for s in self.db.servers() if s["_row"] == sel[0]))

    def select_server(self, name):
        srv = self.db.server(name)
        if srv:
            self.st.set("server", srv)

    def _on_server_changed(self):
        srv = self.st.get("server") or {}
        self._srv_snapshot = dict(srv)
        self._refresh_if_servers()
        self.srv_combo_var.set(srv.get("이름", ""))
        self.st.set("ready", "확인 중")
        self.lbl_cur_srv.configure(text=f"{srv.get('이름', '')}   ·   {srv.get('종류', '')}   ·   {srv.get('호스트', '')}   ·   설정 {srv.get('설정 파일', '')}")
        self.srv_list_load()
        self._save_settings()
        self._fill_if_list()
        self._single_reload()
        self.log("GUI", f"테스트 대상 서버: {srv.get('이름')}")

    def _status_loop(self):
        while True:
            srv = dict(self._srv_snapshot)
            host = str(srv.get("호스트") or "127.0.0.1")
            res = {}
            for col, name, is_admin, _ in PORT_ROLES:
                port = srv.get(col)
                if port in (None, ""):
                    continue
                up = port_open(host, port)
                info = ""
                if up and is_admin:
                    try:
                        info = admin_send(host, port, "STATUS", 2)
                    except OSError as e:
                        info = str(e)
                res[name] = (up, info)
            n_up = sum(u for u, _ in res.values())
            ready = "준비 완료" if res and n_up == len(res) else ("꺼짐" if n_up == 0 else f"일부만 켜짐 {n_up}/{len(res)}")
            if srv.get("종류") in DB.SERVER_KINDS[:2] and res.get("EAI·조회", (False,))[0]:
                if time.time() - getattr(self, "_ver_t", 0) > 15 or getattr(self, "_ver_srv", None) != srv.get("이름"):
                    self._ver_t, self._ver_srv = time.time(), srv.get("이름")
                    v = self._server_version(srv)
                    self.ui(lambda v=v: self.st.set("server_ver", v))
            others = {}                              # 인터페이스별 '대상 서버' (거래 포트만 점검)
            for name, o in dict(getattr(self, "_if_srv_snapshot", {}) or {}).items():
                s2 = o.get("srv")
                if not s2:
                    others[name] = (0, 0, o["ifs"])
                    continue
                ps = [s2.get(c) for c in ("FEP 포트", "HTTP 포트") if s2.get(c) not in (None, "")]
                others[name] = (sum(port_open(str(s2.get("호스트") or "127.0.0.1"), p) for p in ps), len(ps), o["ifs"])
            if srv.get("이름") == (self._srv_snapshot or {}).get("이름"):
                self.ui(lambda r=res, rd=ready, ot=others: (self.st.set("ports", r), self.st.set("other_servers", ot),
                                                            self.st.set("ready", rd)))
            time.sleep(3)

    def _show_ports(self):
        srv = self.st.get("server") or {}
        ports = self.st.get("ports") or {}
        for col, name, _, _ in PORT_ROLES:
            pl, lb, info = self.port_rows[name]
            p = srv.get(col)
            pl.configure(text=f":{p}" if p else "-")
            up, inf = ports.get(name, (None, ""))
            warn = bool(up and inf and ("mode=NORMAL" not in inf or "delay=0ms" not in inf))
            lb.configure(text="없음" if not p else ("열림" if up else "닫힘"),
                         bg=COLORS["off"] if not up else (COLORS["warn"] if warn else COLORS["good"]))
            info.configure(text=(inf + ("   ← 장애 주입 중" if warn else "")) if up else "", foreground=COLORS["warn"] if warn else COLORS["ink"])

    def start_server(self):
        srv = self.st.get("server") or {}
        kind = srv.get("종류")
        self.toggle_console(True)
        if kind == DB.SERVER_KINDS[0]:
            self.bg(self._start_local)
        elif kind == DB.SERVER_KINDS[1]:
            self.run_cmd("docker", ["docker", "compose", "up", "-d", "--build"], SERVER_DIR)
        elif kind == DB.SERVER_KINDS[2]:
            if "모의서버" in self.servers_running and self.servers_running["모의서버"].alive():
                self.log("GUI", "모의 서버가 이미 실행 중입니다")
                return
            self.servers_running["모의서버"] = Proc("모의서버", [sys.executable, "-m", "metatest", "simulate", "-c", str(self.cfg_path()),
                                                          "--db", self.db.path, "--server", srv["이름"]], ROOT, self.out_q)
        else:
            messagebox.showinfo("외부 서버", "외부 서버는 이 프로그램에서 켜지 않습니다. 서버 담당자에게 기동을 요청하세요.")

    def _jar_candidates(self):
        """받아 둔 sample-fep-server.jar 후보 (공유 폴더 위치, 툴 폴더, 다운로드 폴더)."""
        out = []
        for d in (ROOT.parent, ROOT, Path.home() / "Downloads", Path.home() / "다운로드"):
            f = d / "sample-fep-server.jar"
            try:
                if f.exists() and f.resolve() != JAR.resolve():
                    out.append(f)
            except OSError:
                pass
        return out

    def _find_jar(self):
        """sample-server/target 의 jar가 없거나, 받아 둔 jar가 더 새것이면 그것으로 바꾼다."""
        cands = self._jar_candidates()
        newest = max(cands, key=lambda f: f.stat().st_mtime, default=None)
        if newest and (not JAR.exists() or newest.stat().st_mtime > JAR.stat().st_mtime + 1):
            try:
                JAR.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(newest, JAR)
                self.log("GUI", f"새 jar로 바꿈: {newest} → {JAR}")
            except OSError as e:
                self.log("GUI", f"jar 복사 실패 (서버가 켜져 있어 파일이 잠겼을 수 있음): {e}")
        src = SERVER_DIR / "src"
        if JAR.exists() and src.exists():
            try:
                newest_src = max((f.stat().st_mtime for f in src.rglob("*.java")), default=0)
                if newest_src > JAR.stat().st_mtime + 60 and not (newest and newest.stat().st_mtime >= newest_src):
                    self.log("GUI", "참고: 샘플 서버 소스가 jar보다 새것입니다. 공유 폴더의 새 sample-fep-server.jar를 받거나 고급 모드 'jar 빌드'를 누르세요")
            except OSError:
                pass
        return JAR.exists()

    def _server_version(self, srv):
        """샘플 서버 /server-info 버전. 없으면 'old' (예전 jar), 연결 안 되면 None."""
        import urllib.request
        import urllib.error
        port = srv.get("HTTP 포트")
        if not port:
            return None
        try:
            with urllib.request.urlopen(f"http://{srv.get('호스트') or '127.0.0.1'}:{port}/server-info", timeout=1.5) as r:
                v = json.loads(r.read().decode("utf-8")).get("version", "")
                return v if v >= SAMPLE_MIN_VERSION else f"old {v}"
        except urllib.error.HTTPError:
            return "old (버전 정보 없음)"
        except Exception:
            return None

    def restart_server(self):
        srv = self.st.get("server") or {}
        kind = srv.get("종류")
        if kind not in DB.SERVER_KINDS[:2]:
            messagebox.showinfo("다시 켜기", "샘플 서버(내 PC·도커)만 이 버튼으로 다시 켭니다.")
            return
        self.toggle_console(True)
        self.bg(self._restart_work, dict(srv))

    def _restart_work(self, srv):
        host = str(srv.get("호스트") or "127.0.0.1")
        if srv.get("종류") == DB.SERVER_KINDS[1]:                 # 도커: 새 jar로 이미지 다시 만들고 컨테이너 새로
            self._find_jar()
            self.log("GUI", "도커: 새 jar로 이미지를 다시 만들고 컨테이너를 새로 띄웁니다 (1~2분)")
            self.ui(lambda: self.run_cmd("docker", ["docker", "compose", "up", "-d", "--build", "--force-recreate"], SERVER_DIR))
            return
        for name, p in list(self.servers_running.items()):     # 이 프로그램이 켠 서버
            if p.alive():
                p.stop()
        for col in ("관리 포트", "기관 관리 포트"):              # 다른 창에서 켠 서버: 관리 명령으로 끄기
            port = srv.get(col)
            if port and port_open(host, port):
                try:
                    self.log("GUI", f"관리 포트 {port}: {admin_send(host, port, 'SHUTDOWN', 2)}")
                except OSError as e:
                    self.log("GUI", f"관리 포트 {port}: {e}")
        time.sleep(2)
        busy = [srv.get(c) for c in ("FEP 포트", "HTTP 포트", "기관 포트") if srv.get(c) and port_open(host, srv.get(c))]
        if busy:                                                # 예전 jar는 SHUTDOWN을 모름 → 포트를 쓰는 프로그램 종료
            self._kill_ports(busy)
            time.sleep(2)
        busy = [p for p in busy if port_open(host, p)]
        if busy:
            self.log("GUI", f"포트 {busy}가 아직 열려 있습니다. 예전 서버 창(검은 창)을 닫거나 작업 관리자에서 java를 끝낸 뒤 [▶ 켜기]를 누르세요")
            return
        self._find_jar()
        self._start_local()
        time.sleep(1)
        v = self._server_version(srv)
        self.log("GUI", f"샘플 서버 버전: {v or '확인 안 됨'}")
        self.ui(lambda: self.st.set("server_ver", v))

    def _kill_ports(self, ports):
        """그 포트를 듣고 있는 프로그램(예전 샘플 서버 java)을 끝낸다."""
        import subprocess
        pids = set()
        try:
            if WIN:
                out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=10).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 5 and "LISTEN" in parts[3].upper() and any(parts[1].endswith(f":{p}") for p in ports):
                        pids.add(parts[4])
            else:
                for p in ports:
                    out = subprocess.run(["lsof", "-t", f"-iTCP:{p}", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=10).stdout
                    pids.update(x for x in out.split() if x.isdigit())
        except (OSError, subprocess.SubprocessError) as e:
            self.log("GUI", f"포트를 쓰는 프로그램 찾기 실패: {e}")
            return
        for pid in pids:
            if pid in ("0", str(os.getpid())):
                continue
            self.log("GUI", f"예전 서버 종료: PID {pid}")
            try:
                if WIN:
                    subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=10)
                else:
                    os.kill(int(pid), 15)
            except (OSError, subprocess.SubprocessError) as e:
                self.log("GUI", f"PID {pid} 종료 실패: {e}")

    def _start_local(self):
        if not self._find_jar():
            self.log("GUI", "jar가 없습니다. sample-fep-server.jar 를 sample-server/target/ 에 복사하거나 고급 모드의 'jar 빌드'를 누르세요")
            return
        jh = os.environ.get("JAVA_HOME")
        java = str(Path(jh) / "bin" / "java") if jh and (Path(jh) / "bin" / ("java.exe" if WIN else "java")).exists() else "java"
        cmd = [java, "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-jar", str(JAR)]
        for name, args, port in (("기관", ["--spring.profiles.active=institution"], 9200), ("FEP", [], 9100)):
            if port_open("127.0.0.1", port):
                self.log("GUI", f"{name}: 포트 {port}가 이미 열려 있어 건너뜀")
                continue
            try:
                self.servers_running[name] = Proc(name, cmd + args, SERVER_DIR, self.out_q)
            except FileNotFoundError:
                self.log("GUI", "java를 찾지 못했습니다. Java 21을 설치하고 PATH 또는 JAVA_HOME을 설정하세요")
                return
            self.log("GUI", f"{name} 켜는 중… (포트 {port})")
            for _ in range(60):
                if port_open("127.0.0.1", port):
                    self.log("GUI", f"{name} 기동 완료 (포트 {port})")
                    break
                if not self.servers_running[name].alive():
                    self.log("GUI", f"{name} 기동 실패: 위 출력 확인")
                    return
                time.sleep(0.5)

    def stop_server(self):
        if (self.st.get("server") or {}).get("종류") == DB.SERVER_KINDS[1]:
            self.run_cmd("docker", ["docker", "compose", "down"], SERVER_DIR)
        for name, p in list(self.servers_running.items()):
            if p.alive():
                self.log("GUI", f"{name} 끄는 중")
                self.bg(p.stop)
        self.servers_running = {k: v for k, v in self.servers_running.items() if v.alive()}

    def run_cmd(self, name, args, cwd, on_exit=None):
        try:
            return Proc(name, args, cwd, self.out_q, on_exit)
        except FileNotFoundError:
            self.log("GUI", f"'{args[0]}' 명령을 찾을 수 없습니다 (설치·PATH 확인)")

    def admin(self, role, command):
        srv = self.st.get("server") or {}
        port, host = srv.get(role), str(srv.get("호스트") or "127.0.0.1")
        if not port:
            messagebox.showinfo("장애 주입", f"이 서버에는 {role}가 없습니다.")
            return

        def work():
            try:
                r = admin_send(host, port, command)
                ok = r.startswith("OK")
            except OSError as e:
                r, ok = f"연결 실패: {e}", False
            self.log("관리", f"{host}:{port} {command} → {r}")
            self.ui(lambda: self.fault_result.configure(text=f"{'✔' if ok else '✖'} {command} → {r[:80]}",
                                                        fg=COLORS["primary_d"] if ok else COLORS["bad"]))
        self.bg(work)

    def run_burst(self):
        try:
            json.loads(self.v_bdata.get())
        except ValueError as e:
            messagebox.showerror("요청 데이터", f"JSON 형식 오류: {e}")
            return
        self.toggle_console(True)
        self.run_job("burst", ["--if", self.v_bif.get(), "-n", self.v_bn.get(), "--data", self.v_bdata.get()])

    # ================================================================== ✉ 1건 보내 보기
    def _page_single(self, p):
        self.page_title(p, "1건 보내 보기", "인터페이스를 고르면 그 인터페이스의 항목으로 입력 칸이 바뀝니다. 값을 채워 '보내기'를 누르면 결과가 오른쪽에 나옵니다.",
                        "tab_single")
        body = ttk.PanedWindow(p, orient=tk.HORIZONTAL)
        body.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(body)
        body.add(left, weight=3)
        top = ttk.Frame(left)
        top.pack(fill=tk.X)
        ttk.Label(top, text="인터페이스", font=(self.fam, 12, "bold")).pack(side=tk.LEFT)
        self.v_if = tk.StringVar(value=self.s.get("single_if") or "IF-FEP-001")
        self.cb_if = ttk.Combobox(top, textvariable=self.v_if, width=18, font=(self.fam, 12))
        self.cb_if.pack(side=tk.LEFT, padx=6)
        self.cb_if.bind("<<ComboboxSelected>>", lambda e: self._single_reload())
        self.cb_if.bind("<Return>", lambda e: self._single_reload())
        self.if_info = tk.Label(left, text="", fg=COLORS["primary_d"], anchor="w", justify=tk.LEFT, font=(self.fam, 10))
        self.if_info.pack(fill=tk.X, pady=(4, 6))
        self.form = ttk.LabelFrame(left, text="보낼 값", style="Card.TLabelframe")
        self.form.pack(fill=tk.X)
        extra = ttk.Frame(left)
        self.advanced(extra, fill=tk.X, pady=(6, 0))
        ttk.Label(extra, text="추가 항목(JSON)").pack(side=tk.LEFT)
        self.v_extra = tk.StringVar()
        tip(ttk.Entry(extra, textvariable=self.v_extra, width=40), "레이아웃에 없는 항목을 더 보낼 때 (HTTP). 예) {\"channel\": \"APP\"}"
            ).pack(side=tk.LEFT, padx=4, fill=tk.X, expand=True)
        bf = ttk.Frame(left)
        bf.pack(fill=tk.X, pady=8)
        ttk.Button(bf, text="보내기", style="Big.Primary.TButton", command=self.send_single).pack(side=tk.LEFT)
        tip(ttk.Button(bf, text="미리보기", command=self.preview_single), "실제로 나갈 전문을 항목별로 보여 줍니다. 보내지는 않습니다").pack(side=tk.LEFT, padx=6)
        tip(ttk.Button(bf, text="📝 입력 에디터", command=self.open_input_editor),
            "지금 입력을 JSON·XML·전문 세 칸으로 나란히 보여 줍니다. 아무 칸이나 고치면 나머지가 자동으로 바뀌고, 반복 행(다건)도 늘리고 줄일 수 있습니다"
            ).pack(side=tk.LEFT)
        b2 = ttk.Frame(bf)
        self.advanced(b2, side=tk.LEFT)
        tip(ttk.Button(b2, text="같은 거래 재전송", command=lambda: self.send_follow("0201")),
            "방금 보낸 거래를 같은 거래번호로 다시 보냄(0201). 원래 결과가 그대로 와야 정상").pack(side=tk.LEFT)
        tip(ttk.Button(b2, text="이 거래 취소", command=lambda: self.send_follow("0420")), "방금 보낸 거래를 취소(0420)").pack(side=tk.LEFT, padx=6)
        bf3 = ttk.Frame(left)
        bf3.pack(fill=tk.X)
        ttk.Button(bf3, text="원장(서버 기록) 확인", command=lambda: self.ledger_lookup(self.last_txn)).pack(side=tk.LEFT)
        ttk.Button(bf3, text="전문 로그 보기", command=lambda: self.log_search(self.last_txn)).pack(side=tk.LEFT, padx=6)
        self.lbl_last = ttk.Label(bf3, text="", style="Hint.TLabel")
        self.lbl_last.pack(side=tk.LEFT, padx=6)
        right = ttk.LabelFrame(body, text="결과", style="Card.TLabelframe")
        body.add(right, weight=2)
        self.single_verdict = tk.Label(right, text="", font=(self.fam, 15, "bold"), anchor="w", justify=tk.LEFT, wraplength=440)
        self.single_verdict.pack(fill=tk.X)
        self.single_verdict.bind("<Configure>", lambda e: self.single_verdict.configure(wraplength=max(200, e.width - 8)))
        self.single_out = ScrolledText(right, font=(self.mono, 10), width=50)
        self.single_out.pack(fill=tk.BOTH, expand=True)
        self.single_out.tag_configure("h", foreground=COLORS["primary_d"], font=(self.mono, 10, "bold"))
        self.after(300, lambda: (self._fill_if_list(), self._single_reload()))

    def _fill_if_list(self):
        if not hasattr(self, "cb_if"):
            return
        ids = []
        try:
            ids += [k for k in self.load_cfg().get("interfaces", {}) if k != "default" and not any(ch in k for ch in "*?[")]
        except Exception:
            pass
        ids += [str(r["인터페이스 ID"]) for r in self.db.rows(DB.SHEET_IFS)[1] if r.get("인터페이스 ID")]
        self.cb_if.configure(values=list(dict.fromkeys(ids or ["IF-FEP-001", "IF-EAI-001"])))

    def _case_sample(self, if_id):
        grp = self.st.get("group")
        rows = self.db.rows(DB.SHEET_CASES)[1]
        rows.sort(key=lambda r: r.get(DB.GROUP_COL) != grp)
        for r in rows:
            if str(r.get("인터페이스 ID")) != if_id or r.get("시나리오 유형") not in (None, "정상"):
                continue
            try:
                d = json.loads(r.get("요청 데이터") or "")
            except ValueError:
                continue
            if isinstance(d, dict) and "_mode" not in d and "test_flag" not in d:
                return {k: v for k, v in d.items() if not k.startswith("_")}
        return {}

    def _single_reload(self, prefill=None):
        if not hasattr(self, "form"):
            return
        from metatest.config import interface_conf
        for w in self.form.winfo_children():
            w.destroy()
        self.form_vars, self.form_meta = {}, []
        if_id = self.v_if.get().strip() or "default"
        try:
            cfg = self.load_cfg()
            conf = interface_conf(cfg, if_id)
        except Exception as e:
            self.cur = None
            self.if_info.configure(text=f"설정을 읽지 못했습니다: {e}", fg=COLORS["bad"])
            return
        pf = cfg.get("protocol_fields", {})
        proto = conf.get("protocol", "tcp").lower()
        lname = conf.get("request_layout")
        layout = cfg.get("layouts", {}).get(lname) or []
        req_fmt = MF.norm(conf.get("request_format"), "fixed" if proto == "tcp" else "json")
        res_fmt = MF.norm(conf.get("response_format"), "fixed" if proto == "tcp" else "json")
        res_layout = cfg.get("layouts", {}).get(conf.get("response_layout")) or layout
        self.cur = {"cfg": cfg, "conf": conf, "layout": layout, "res_layout": res_layout, "proto": proto, "if_id": if_id,
                    "req_fmt": req_fmt, "res_fmt": res_fmt}
        self.form_lists = {}
        code_f = pf.get("code_field", "resp_code")
        req = [f for f in layout if not f.get("response") and f["name"] != code_f]
        sample = prefill if prefill is not None else self._case_sample(if_id)
        name = next((r.get("인터페이스명") for r in self.db.rows(DB.SHEET_IFS)[1] if r.get("인터페이스 ID") == if_id), "") or ""
        where = f"{str(conf.get('method') or 'POST').upper()} {conf.get('url')}" if proto == "http" else f"{conf.get('host')}:{conf.get('port')}"
        if conf.get("_server"):
            where += f" (대상 서버: {conf['_server']})"
        common = self._common_fields(pf)
        st_req, st_res = LY.structure(layout, common), LY.structure(res_layout, common)
        size = f"{LY.total_length(layout)}바이트" + ("" if LY.is_fixed_size(layout) else "+반복") if layout else ""
        row_if = next((r for r in self.db.rows(DB.SHEET_IFS)[1] if r.get("인터페이스 ID") == if_id), {})
        warn = ""
        from metatest.config import http_missing
        if http_missing(cfg, if_id, conf):
            warn += "  ⛔ 엔드포인트·HTTP 메서드가 비어 있어 보낼 수 없음 (인터페이스 목록에서 채우기)"
        for col, actual in (("요청 구조", st_req), ("응답 구조", st_res)):
            want = row_if.get(col)
            if LY.is_multi(want) and actual == "단건":
                warn += f"  ⚠ 인터페이스 목록은 {col} '{want}'인데 레이아웃에 반복 항목(type: LIST)이 없음"
        self.if_info.configure(text=f"{if_id} {name}  ·  {'HTTP' if proto == 'http' else 'TCP'} → {where}  ·  "
                                    f"요청 {MF.label(req_fmt)}·{st_req} / 응답 {MF.label(res_fmt)}·{st_res}"
                                    + (f"  ·  항목 {len(req)}개, 전문 {size}" if layout else "") + warn,
                               fg=COLORS["warn"] if warn else COLORS["primary_d"])
        counts = {f.get("count_field") for f in layout if LY.is_list(f)}
        adv = self.st.get("mode") == "고급"
        if not req:
            keys = [pf.get("msg_type_field", "msg_type"), pf.get("txn_id_field", "txn_id")] + (list(sample) or ["amount"])
            req = [{"name": k, "length": 0, "type": "AN"} for k in dict.fromkeys(keys)]
            ttk.Label(self.form, text="이 인터페이스는 설정 파일에 전문 형식(request_layout)이 없어 기본 항목으로 만들었습니다.",
                      style="Hint.TLabel", wraplength=600).grid(row=0, column=0, columnspan=4, sticky="w")
        enc = conf.get("encoding", "euc-kr")
        auto_fields = {pf.get("txn_id_field"), pf.get("if_id_field")}
        row = 1
        for f in req:
            n = f["name"]
            if LY.is_list(f):
                self._list_widget(f, sample.get(n), row, enc)
                row += 1
                continue
            if n in counts:
                var = tk.StringVar(value="")
                self.form_vars[n] = var
                ttk.Label(self.form, text=f.get("label", n), font=(self.fam, 11, "bold")).grid(row=row, column=0, sticky="w", padx=4, pady=2)
                ttk.Entry(self.form, textvariable=var, width=30).grid(row=row, column=1, sticky="w", padx=4)
                tk.Label(self.form, text=f"숫자 {f['length']}자리", fg=COLORS["muted"], font=(self.fam, 10)).grid(row=row, column=2, sticky="w", padx=4)
                ttk.Label(self.form, text="비우면 아래 행 수로 자동 (일부러 틀리게 넣으면 건수 불일치 테스트)", style="Hint.TLabel"
                          ).grid(row=row, column=3, sticky="w", padx=4)
                row += 1
                continue
            if n == pf.get("txn_id_field"):
                val = "{AUTO}"
            elif n == pf.get("if_id_field"):
                val = if_id
            elif n in sample:
                val = sample[n]
            elif n == pf.get("msg_type_field"):
                val = pf.get("default_msg_type", "0200")
            else:
                val = f.get("default", f.get("example", ""))
            var = tk.StringVar(value=str(val))
            self.form_vars[n] = var
            if n in auto_fields and not adv:      # 쉬운 모드: 자동으로 채워지는 칸은 숨김
                continue
            ttk.Label(self.form, text=f.get("label", n) + (f" ({n})" if adv and f.get("label") else ""), font=(self.fam, 11, "bold")
                      ).grid(row=row, column=0, sticky="w", padx=4, pady=2)
            choices = f.get("values")
            if choices is None and n == pf.get("msg_type_field"):
                choices = [pf.get("default_msg_type", "0200"), pf.get("retransmit_msg_type", "0201"), pf.get("cancel_msg_type", "0420")]
            w = ttk.Combobox(self.form, textvariable=var, values=[str(c) for c in choices], width=27) if choices else \
                ttk.Entry(self.form, textvariable=var, width=30)
            w.grid(row=row, column=1, sticky="w", padx=4)
            fmt = (f"{'숫자' if f.get('type', 'AN').upper() == 'N' else '글자'} {f['length']}자리") if f.get("length") else ""
            lb = tk.Label(self.form, text=fmt, fg=COLORS["muted"], font=(self.fam, 10))
            lb.grid(row=row, column=2, sticky="w", padx=4)
            ttk.Label(self.form, text=f.get("desc", ""), style="Hint.TLabel").grid(row=row, column=3, sticky="w", padx=4)
            self.form_meta.append((f, var, lb))
            var.trace_add("write", lambda *_, ff=f, vv=var, l=lb, b=fmt: self._validate(ff, vv, l, b, enc))
            self._validate(f, var, lb, fmt, enc)
            row += 1
        if not adv:
            ttk.Label(self.form, text="거래번호·인터페이스ID는 자동으로 채워집니다 (고급 모드에서 보임).", style="Hint.TLabel"
                      ).grid(row=row, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.s["single_if"] = if_id

    def _common_fields(self, pf):
        return {pf.get(k) for k in ("txn_id_field", "if_id_field", "msg_type_field", "code_field")} | {"resp_msg", "test_flag"}

    def _list_widget(self, f, rows, row, enc):
        """반복 항목(다건): 행 추가·삭제가 되는 작은 표."""
        subs = [x for x in f.get("fields") or [] if not LY.is_list(x)]
        mx = int(f.get("max", 0) or 0)
        box = ttk.LabelFrame(self.form, text=f"↻ {f.get('label', f['name'])} – 반복 행" + (f" (최대 {mx}건)" if mx else ""),
                             style="Card.TLabelframe")
        box.grid(row=row, column=0, columnspan=4, sticky="ew", padx=4, pady=4)
        tbl = ttk.Frame(box)
        tbl.pack(fill=tk.X)
        info = {"def": f, "subs": subs, "rows": [], "tbl": tbl, "enc": enc}
        self.form_lists[f["name"]] = info
        for j, sf in enumerate(subs):
            ttk.Label(tbl, text=f"{sf.get('label', sf['name'])} ({'숫자' if sf.get('type', 'AN').upper() == 'N' else '글자'} {sf['length']})",
                      style="Hint.TLabel").grid(row=0, column=j + 1, sticky="w", padx=2)
        bar = ttk.Frame(box)
        bar.pack(fill=tk.X, pady=(4, 0))
        cnt = ttk.Label(bar, text="", style="Hint.TLabel")
        info["cnt"] = cnt

        def add(vals=None):
            if mx and len(info["rows"]) >= mx + 1:
                messagebox.showinfo("반복 행", f"최대 {mx}건입니다. (최대 초과 테스트용으로 {mx + 1}행까지는 넣을 수 있음)")
                return
            r = len(info["rows"]) + 1
            cells = {"_lbl": ttk.Label(tbl, text=f"{r}")}
            cells["_lbl"].grid(row=r, column=0, padx=2)
            for j, sf in enumerate(subs):
                v = tk.StringVar(value=str((vals or {}).get(sf["name"], sf.get("example", sf.get("default", "")))))
                e = tk.Entry(tbl, textvariable=v, width=max(6, min(22, int(sf["length"]) + 2)), relief=tk.SOLID, bd=1)
                e.grid(row=r, column=j + 1, sticky="w", padx=2, pady=1)
                v.trace_add("write", lambda *_, ee=e, vv=v, ff=sf: self._validate_cell(ff, vv, ee, enc))
                self._validate_cell(sf, v, e, enc)
                cells[sf["name"]] = (v, e)
            info["rows"].append(cells)
            cnt.configure(text=f"지금 {len(info['rows'])}행")

        def remove():
            if not info["rows"]:
                return
            cells = info["rows"].pop()
            for k, c in cells.items():
                (c if k == "_lbl" else c[1]).destroy()
            cnt.configure(text=f"지금 {len(info['rows'])}행")
        ttk.Button(bar, text="＋ 행 추가", command=add).pack(side=tk.LEFT)
        ttk.Button(bar, text="－ 마지막 행 삭제", command=remove).pack(side=tk.LEFT, padx=6)
        cnt.pack(side=tk.LEFT, padx=8)
        try:
            init = LY.rows_of(rows) if rows is not None else [None]
        except LY.LayoutError:
            init = [None]
        for r in init:
            add(r)
        cnt.configure(text=f"지금 {len(info['rows'])}행")

    def _validate_cell(self, f, var, entry, enc):
        v = var.get()
        bad = False
        try:
            bad = len(v.encode(enc)) > int(f["length"])
        except UnicodeEncodeError:
            bad = True
        if f.get("type", "AN").upper() == "N" and v and not v.lstrip("-").isdigit():
            bad = True
        entry.configure(bg="#ffcdd2" if bad else "white")
        return bad

    def _validate(self, f, var, lb, base, enc):
        v = var.get()
        if not f.get("length") or v == "{AUTO}":
            lb.configure(text=base, fg=COLORS["muted"])
            return
        problems = []
        try:
            blen = len(v.encode(enc))
        except UnicodeEncodeError:
            blen, problems = len(v), [f"{enc}로 못 바꾸는 글자"]
        if blen > int(f["length"]):
            problems.append(f"{blen}자리로 {f['length']}자리 넘음")
        if f.get("type", "AN").upper() == "N" and v and not v.lstrip("-").isdigit():
            problems.append("숫자만 넣으세요")
        if problems:
            lb.configure(text="⚠ " + ", ".join(problems), fg=COLORS["bad"])
        else:
            lb.configure(text=f"{base} (지금 {blen})" if v else base, fg=COLORS["muted"])

    def _collect(self, for_send=False):
        data = {k: v.get().strip() for k, v in self.form_vars.items()}
        if self.cur["req_fmt"] != "fixed":          # JSON·XML은 빈 항목을 보내지 않음
            data = {k: v for k, v in data.items() if v != ""}
        list_bad = []
        for name, info in getattr(self, "form_lists", {}).items():
            rows = []
            for i, cells in enumerate(info["rows"], 1):
                rows.append({k: c[0].get().strip() for k, c in cells.items() if k != "_lbl"})
                for sf in info["subs"]:
                    v, e = cells[sf["name"]]
                    if self._validate_cell(sf, v, e, info["enc"]):
                        list_bad.append(f"{info['def'].get('label', name)}[{i}].{sf.get('label', sf['name'])}")
            data[name] = rows
            mx = int(info["def"].get("max", 0) or 0)
            if mx and len(rows) > mx:
                list_bad.append(f"{info['def'].get('label', name)} {len(rows)}행 (최대 {mx}건 초과)")
        if self.v_extra.get().strip():
            try:
                extra = json.loads(self.v_extra.get())
                if not isinstance(extra, dict):
                    raise ValueError("JSON 객체 {…} 여야 합니다")
                data.update({k: str(v) for k, v in extra.items()})
            except ValueError as e:
                messagebox.showerror("추가 항목", f"JSON 형식 오류: {e}")
                return None
        bad = [f"{f.get('label', f['name'])} ({lb.cget('text').lstrip('⚠ ')})" for f, var, lb in self.form_meta
               if str(lb.cget("fg")) == COLORS["bad"]] + list_bad
        self.single_malformed = False
        if bad and self.cur["req_fmt"] != "fixed":
            if for_send and not messagebox.askyesno(
                    "자리수 확인", "다음 항목이 레이아웃 자리수와 맞지 않습니다.\n\n  · " + "\n  · ".join(bad) +
                    f"\n\n요청 형식이 {MF.label(self.cur['req_fmt'])}이라 그대로 보낼 수는 있습니다. 보낼까요?"):
                return None
            return data
        if bad:
            if not for_send:
                return data
            if not messagebox.askyesno(
                    "형식이 맞지 않는 항목", "다음 항목이 전문 형식에 맞지 않아 정상 전문을 만들 수 없습니다.\n\n  · " + "\n  · ".join(bad) +
                    "\n\n아니요 = 보내지 않고 돌아가서 고치기 (보통 이것)\n"
                    "예 = 형식 오류 테스트: 잘못된 전문을 일부러 그대로 보내 서버가 어떻게 처리하는지 확인 (정상이면 형식 오류 응답코드)",
                    icon="warning", default="no"):
                return None
            self.single_malformed = True
        return data

    def _sent_text(self, fields, layout):
        """보낸 본문을 요청 형식 그대로 (한 줄, 600자까지)."""
        try:
            m = str(self.cur["conf"].get("method") or "POST").upper()
            if self.cur["proto"] == "http" and m in ("GET", "DELETE", "HEAD"):
                from metatest.transport import HttpClient
                from urllib.parse import unquote
                t = f"{m} " + unquote(HttpClient(self.cur["conf"], self.cur["cfg"].get("layouts", {})).query_url(fields))
            elif self.cur["req_fmt"] == "json":
                t = json.dumps(fields, ensure_ascii=False)
            else:
                enc = self.cur["conf"].get("encoding", "euc-kr")
                t = MF.to_text(LY.fill_counts(layout, fields) if layout else fields, self.cur["req_fmt"], layout, enc,
                               self.cur["conf"].get("xml_root", "message"))
                t = re.sub(r">\s+<", "><", t)
        except Exception:
            t = json.dumps(fields, ensure_ascii=False)
        return t[:600] + (" …" if len(t) > 600 else "")

    # ------------------------------------------------------------------ 입력 에디터 (JSON·XML·전문 동시 보기)
    def _editor_ctx(self, if_id):
        from metatest.config import interface_conf
        cfg = self.load_cfg()
        conf = interface_conf(cfg, if_id or "default")
        proto = conf.get("protocol", "tcp").lower()
        pf = cfg.get("protocol_fields", {})
        return {"layout": cfg.get("layouts", {}).get(conf.get("request_layout")) or [],
                "fmt": MF.norm(conf.get("request_format"), "fixed" if proto == "tcp" else "json"),
                "enc": conf.get("encoding", "euc-kr"), "root": conf.get("xml_root", "message"),
                "common": LY.common_fields(pf)}

    def _if_ids(self):
        return list(self.cb_if.cget("values")) if hasattr(self, "cb_if") else []

    def open_input_editor(self, if_id=None, fields=None, on_apply=None):
        """1건 보내기에서 열면 지금 입력으로, 적용하면 화면에 다시 채운다."""
        from metatest.input_editor import InputEditor
        if on_apply is None:
            if not self.cur:
                return
            if_id = self.cur["if_id"]
            fields = self._collect() or {}

            def on_apply(f, iid):
                if iid != self.v_if.get():
                    self.v_if.set(iid)
                self._single_reload(prefill={k: v for k, v in f.items() if not str(k).startswith("_")})
                self.log("GUI", f"입력 에디터 값 적용: {iid}")
        InputEditor(self, self._editor_ctx, if_id or "default", fields, on_apply, self._if_ids(), fam=self.fam)

    def _case_editor(self, get, setter, vals):
        """케이스 편집 창의 '요청 데이터' → 입력 에디터. 건수 칸·빈 값·자동 채번 항목은 빼고 JSON으로 되돌려 쓴다."""
        if_id = str(vals().get("인터페이스 ID") or "").strip() or "default"
        try:
            data = json.loads(get() or "{}")
        except ValueError:
            data = {}

        def apply(f, iid):
            ctx = self._editor_ctx(iid)
            counts = {x.get("count_field") for x in ctx["layout"] if LY.is_list(x)}
            out = {k: v for k, v in f.items() if k not in counts and v not in ("", None) and k not in ("txn_id", "if_id")}
            setter(json.dumps(out, ensure_ascii=False))
        self.open_input_editor(if_id, data if isinstance(data, dict) else {}, apply)

    def preview_single(self):
        if not self.cur:
            return
        from metatest import layout as L
        from metatest.transport import frame
        from metatest.txn import fill_fields
        data = self._collect()
        if data is None:
            return
        cfg, conf, layout = self.cur["cfg"], self.cur["conf"], self.cur["layout"]
        fields = fill_fields(cfg, self.cur["if_id"], data)
        out = [(f"=== 미리보기 (아직 보내지 않음) · 요청 {MF.label(self.cur['req_fmt'])} / 응답 {MF.label(self.cur['res_fmt'])}\n", "h")]
        if self.cur["proto"] == "http":
            out.append(("HTTP POST " + conf.get("url", "") + "\n", None))
        if self.cur["req_fmt"] != "fixed":
            out.append((MF.to_text(fields, self.cur["req_fmt"], layout, conf.get("encoding", "euc-kr"), conf.get("xml_root", "message"))
                        + "\n\n", None))
        else:
            enc, hl = conf.get("encoding", "euc-kr"), int(conf.get("length_header", 4))
            try:
                body = L.build(layout, fields, enc)
            except L.LayoutError as e:
                self._single_show(out + [(f"전문을 만들 수 없음: {e}\n\n", None)])
                return
            if self.cur["proto"] == "http":
                hl = 0
            raw = frame(body, hl)
            out.append(((f"길이 '{raw[:hl].decode()}' + " if hl else "") + f"본문 {len(body)}바이트\n", None))
            pos = 0
            for path, f, _ in LY.flatten(layout, LY.fill_counts(layout, fields)):
                if LY.is_list(f):
                    out.append((f"    ↻ {f.get('label', f['name'])} 반복 시작\n", None))
                    continue
                ln = int(f["length"])
                out.append((f"{pos:>4}~{pos + ln - 1:<4} {path} {f.get('label', '')} [{body[pos:pos + ln].decode(enc, 'replace')}]\n", None))
                pos += ln
            out.append(("\n", None))
        self._single_show(out)

    def send_follow(self, mt):
        if not self.last_txn or not self.cur:
            messagebox.showinfo("거래 없음", "먼저 '보내기'로 원거래를 보내세요.")
            return
        pf = self.cur["cfg"].get("protocol_fields", {})
        keep = {k: v.get() for k, v in self.form_vars.items()}
        for k, v in ((pf.get("msg_type_field", "msg_type"), mt), (pf.get("txn_id_field", "txn_id"), self.last_txn), ("test_flag", "")):
            if k in self.form_vars:
                self.form_vars[k].set(v)
        self.send_single()
        for k, v in keep.items():
            self.form_vars[k].set(v)

    def send_single(self):
        if not self.cur:
            self._single_reload()
            if not self.cur:
                return
        from metatest.transport import make_client
        from metatest.txn import fill_fields
        from metatest.config import http_missing
        why = http_missing(self.cur["cfg"], self.cur["if_id"], self.cur["conf"])
        if why:
            self.single_verdict.configure(text="⛔ " + why, fg=COLORS["bad"])
            if messagebox.askyesno("실행 불가", why + "\n\n인터페이스 목록에서 이 인터페이스를 열어 채울까요?"):
                self.open_table(DB.SHEET_IFS, self.cur["if_id"])
            return
        data = self._collect(for_send=True)
        if data is None:
            return
        malformed = self.single_malformed and self.cur["req_fmt"] == "fixed"
        cfg, conf, if_id, layout = self.cur["cfg"], dict(self.cur["conf"]), self.cur["if_id"], self.cur["layout"]
        pf = cfg.get("protocol_fields", {})
        code_f = pf.get("code_field", "resp_code")
        self.single_verdict.configure(text="⏳ 보내는 중…", fg=COLORS["muted"])

        def work():
            try:
                fields = fill_fields(cfg, if_id, data)
                client = make_client(conf, cfg["layouts"])

                raw = None
                if malformed:
                    from metatest import layout as L
                    raw = L.build_loose(client.req_layout or layout, fields, client.enc)

                async def go():
                    try:
                        return await client.send(fields, raw_body=raw)
                    finally:
                        await client.close()
                res = asyncio.run(go())
            except Exception as e:
                self.ui(lambda e=e: (self._single_show([(f"오류: {e}\n\n", None)]),
                                 self.single_verdict.configure(text="✖ 보내지 못함", fg=COLORS["bad"])))
                return
            tid = fields.get(pf.get("txn_id_field", "txn_id"))
            self.last_txn = tid
            code = res.code(code_f)
            labels = {}
            for lay_ in (self.cur.get("res_layout") or [], layout):   # 응답 항목 이름이 먼저
                for path, f, _ in LY.flatten(lay_, {}):
                    labels.setdefault(f["name"], f.get("label", f["name"]))
                for f in lay_:
                    for sf in f.get("fields") or []:
                        labels.setdefault(sf["name"], sf.get("label", sf["name"]))
            lines = [(f"=== {time.strftime('%H:%M:%S')} {if_id}  거래번호 {tid}" + ("  [형식 오류 테스트: 잘못된 전문을 일부러 보냄]" if malformed else "")
                      + "\n", "h"),
                     (f"보냄 ({'쿼리' if str(self.cur['conf'].get('method') or 'POST').upper() in ('GET', 'DELETE', 'HEAD') and self.cur['proto'] == 'http' else MF.label(self.cur['req_fmt'])}): {self._sent_text(fields, layout)}\n", None),
                     (f"결과: {res.status}  {res.elapsed_ms:.0f}ms  {res.detail}\n", None)]
            shown = dict(res.fields)
            if self.cur["res_fmt"] == "fixed":         # 숫자 칸의 앞 0(채움)은 빼고 보여 줌
                import copy
                shown = MF.strip_zeros(self.cur.get("res_layout") or layout, copy.deepcopy(shown))
            for k, v in shown.items():
                if isinstance(v, list):
                    lines.append((f"  ↻ {labels.get(k, k)}: {len(v)}건\n", "h"))
                    for i, r in enumerate(v, 1):
                        lines.append((f"    [{i}] " + ", ".join(f"{labels.get(a, a)}={b}" for a, b in r.items()) + "\n", None))
                else:
                    lines.append((f"  {labels.get(k, k)} = {v}\n", None))
            lines.append(("\n", None))
            if res.status == "BUILD_ERROR":
                verdict, color = f"✖ 보내지 않음: 입력값이 전문 형식에 맞지 않음 ({res.detail})", COLORS["bad"]
                lines.insert(1, ("입력값으로 전문을 만들 수 없어 서버에 보내지 않았습니다. 빨간 표시가 있는 칸을 고치세요.\n", None))
            elif code in pf.get("success_codes", ["00"]):
                verdict, color = f"✔ 정상 응답 (응답코드 {code})", COLORS["good"]
            elif res.status == "OK":
                verdict, color = f"■ 거절·오류 응답 (응답코드 {code} {res.fields.get('resp_msg', '')})".strip(), COLORS["warn"]
            elif res.status == "TIMEOUT":
                verdict, color = f"✖ 응답 없음 ({res.detail})", COLORS["bad"]
            elif res.status == "PARSE_ERROR":
                verdict, color = f"✖ 응답은 왔지만 {MF.label(self.cur['res_fmt'])} 형식으로 읽지 못함 (응답 형식 설정 확인)", COLORS["bad"]
            elif res.status.startswith("HTTP_"):          # 서버는 답했지만 HTTP 오류 상태 (연결은 정상)
                n = res.status[5:]
                verdict, color = f"■ HTTP 오류 응답 {n} – {HTTP_HINT.get(n, 'HTTP 오류')}", COLORS["warn"]
                old = self.st.get("server_ver")
                if n == "404" and old and old.startswith("old"):
                    verdict += "  · 샘플 서버가 예전 버전입니다: 🖥 서버 화면의 [🔄 새 버전으로 다시 켜기]"
                    color = COLORS["bad"]
                lines.insert(1, (f"서버에 연결은 됐고, 서버가 HTTP {n} 로 답했습니다. 내용: {res.detail}\n", None))
            else:
                verdict, color = f"✖ 연결 오류 – 서버에 연결하지 못했거나 연결이 끊김 ({res.detail})", COLORS["bad"]
            if malformed and res.status != "BUILD_ERROR":
                verdict += "  · 형식 오류 테스트"
            self.log("1건", f"{if_id} txn={tid} → {res.status} {res.fields.get(code_f, '')} {res.elapsed_ms:.0f}ms")
            self.ui(lambda: (self._single_show(lines), self.single_verdict.configure(text=verdict, fg=color),
                             self.lbl_last.configure(text=f"마지막 거래번호: {tid}"), self.v_txn.set(tid)))
        self.bg(work)

    # ================================================================== 🔄 입력 만들기·변환 (별도 도구)
    CONV_IN = ["자동 판별", "JSON", "XML", "전문"]
    CONV_OUT = ["JSON", "XML", "전문", "케이스 요청 데이터"]

    def _page_convert(self, p):
        self.page_title(p, "입력 만들기·변환", "인터페이스의 전문 형식에 맞는 입력값을 만들고, JSON·XML·전문(고정길이) 사이에서 바꿉니다. "
                                         "가진 자료가 어떤 모양이든 붙여 넣고 [변환]을 누르세요.", "tab_convert")
        top = ttk.Frame(p)
        top.pack(fill=tk.X)
        ttk.Label(top, text="인터페이스", font=(self.fam, 12, "bold")).pack(side=tk.LEFT)
        self.v_cv_if = tk.StringVar(value=self.s.get("single_if") or "IF-FEP-001")
        self.cb_cv_if = ttk.Combobox(top, textvariable=self.v_cv_if, width=18, font=(self.fam, 12))
        self.cb_cv_if.pack(side=tk.LEFT, padx=6)
        self.cb_cv_if.bind("<<ComboboxSelected>>", lambda e: self.conv_reload())
        self.cb_cv_if.bind("<Return>", lambda e: self.conv_reload())
        ttk.Label(top, text="대상").pack(side=tk.LEFT, padx=(8, 0))
        self.v_cv_side = tk.StringVar(value="요청")
        sd = ttk.Combobox(top, textvariable=self.v_cv_side, values=["요청", "응답"], state="readonly", width=5)
        sd.pack(side=tk.LEFT, padx=4)
        sd.bind("<<ComboboxSelected>>", lambda e: self.conv_reload())
        tip(sd, "요청 = 보낼 값을 만들 때 / 응답 = 받은 응답(예: 전문)을 읽어 볼 때. 레이아웃이 다르면 이것으로 고릅니다")
        self.cv_info = tk.Label(top, text="", fg=COLORS["primary_d"], font=(self.fam, 10), anchor="w", justify=tk.LEFT)
        self.cv_info.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)

        bottom = ttk.Frame(p)
        bottom.pack(fill=tk.X, side=tk.BOTTOM, pady=(6, 0))
        self.cv_msg = tk.Label(bottom, text="", fg=COLORS["muted"], font=(self.fam, 10), anchor="w", justify=tk.LEFT, wraplength=900)
        self.cv_msg.pack(fill=tk.X)
        self.grid_cv = Grid(bottom, self.fam, height=6)
        self.grid_cv.pack(fill=tk.X)

        body = ttk.Frame(p)
        body.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(2, weight=1)
        body.rowconfigure(1, weight=1)
        lh = ttk.Frame(body)
        lh.grid(row=0, column=0, sticky="ew")
        ttk.Label(lh, text="입력", font=(self.fam, 12, "bold")).pack(side=tk.LEFT)
        self.v_cv_src = tk.StringVar(value="자동 판별")
        ttk.Combobox(lh, textvariable=self.v_cv_src, values=self.CONV_IN, state="readonly", width=10).pack(side=tk.LEFT, padx=6)
        tip(ttk.Button(lh, text="빈 틀 만들기", command=self.conv_template),
            "고른 인터페이스의 항목으로 예시값이 들어간 입력 틀을 만듭니다 (형식은 왼쪽 선택, 자동이면 JSON)").pack(side=tk.LEFT)
        ttk.Button(lh, text="지우기", command=lambda: self.cv_in.delete("1.0", tk.END)).pack(side=tk.LEFT, padx=4)
        rh = ttk.Frame(body)
        rh.grid(row=0, column=2, sticky="ew")
        ttk.Label(rh, text="결과", font=(self.fam, 12, "bold")).pack(side=tk.LEFT)
        self.v_cv_dst = tk.StringVar(value="XML")
        cb = ttk.Combobox(rh, textvariable=self.v_cv_dst, values=self.CONV_OUT, state="readonly", width=16)
        cb.pack(side=tk.LEFT, padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.conv_run(quiet=True))
        ttk.Button(rh, text="복사", command=self.conv_copy).pack(side=tk.LEFT)
        self.cv_in = ScrolledText(body, font=(self.mono, 10), width=40, height=12, wrap=tk.CHAR)
        self.cv_in.grid(row=1, column=0, sticky="nsew")
        mid = ttk.Frame(body)
        mid.grid(row=1, column=1, padx=8)
        ttk.Button(mid, text="변환 →", style="Primary.TButton", command=self.conv_run).pack(pady=4)
        tip(ttk.Button(mid, text="← 결과를 입력으로", command=self.conv_swap), "결과를 왼쪽으로 옮겨 다시 다른 형식으로 바꿀 때").pack(pady=4)
        self.cv_out = ScrolledText(body, font=(self.mono, 10), width=40, height=12, wrap=tk.CHAR)
        self.cv_out.grid(row=1, column=2, sticky="nsew")
        act = ttk.Frame(body)
        act.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        tip(ttk.Button(act, text="＋ 테스트 케이스로 저장", command=self.conv_to_case),
            "변환한 값으로 새 테스트 케이스를 만듭니다 (요청 데이터 칸에 들어감)").pack(side=tk.LEFT)
        tip(ttk.Button(act, text="✉ 1건 보내기로 가져가기", command=self.conv_to_single),
            "변환한 값을 '1건 보내 보기' 입력 칸에 채웁니다").pack(side=tk.LEFT, padx=6)
        self.cv_fields = {}
        self.after(400, self.conv_reload)

    def _conv_ctx(self):
        from metatest.config import interface_conf
        if_id = self.v_cv_if.get().strip() or "default"
        cfg = self.load_cfg()
        conf = interface_conf(cfg, if_id)
        proto = conf.get("protocol", "tcp").lower()
        req_l = cfg.get("layouts", {}).get(conf.get("request_layout")) or []
        res_l = cfg.get("layouts", {}).get(conf.get("response_layout")) or req_l
        side = "res" if self.v_cv_side.get() == "응답" else "req"
        layout = res_l if side == "res" else req_l
        return {"cfg": cfg, "conf": conf, "if_id": if_id, "layout": layout, "enc": conf.get("encoding", "euc-kr"),
                "req_layout": req_l, "res_layout": res_l, "side": side,
                "lname": conf.get("response_layout" if side == "res" else "request_layout"),
                "root": conf.get("xml_root", "message"),
                "req": MF.norm(conf.get("request_format"), "fixed" if proto == "tcp" else "json"),
                "res": MF.norm(conf.get("response_format"), "fixed" if proto == "tcp" else "json")}

    def conv_reload(self):
        if not hasattr(self, "cb_cv_if"):
            return
        if hasattr(self, "cb_if"):
            self.cb_cv_if.configure(values=self.cb_if.cget("values"))
        try:
            c = self._conv_ctx()
        except Exception as e:
            self.cv_info.configure(text=f"설정을 읽지 못했습니다: {e}", fg=COLORS["bad"])
            return
        common = self._common_fields(c["cfg"].get("protocol_fields", {}))
        size = f"{LY.total_length(c['layout'])}바이트" + ("" if LY.is_fixed_size(c["layout"]) else "+반복")
        self.cv_info.configure(text=f"이 인터페이스: 요청 {MF.label(c['req'])}·{LY.structure(c['req_layout'], common)} / "
                                    f"응답 {MF.label(c['res'])}·{LY.structure(c['res_layout'], common)}  ·  "
                                    + (f"{'요청' if c['side'] == 'req' else '응답'} 레이아웃 {c['lname']} 항목 {len(c['layout'])}개, 전문 {size}"
                                       if c["layout"] else "레이아웃 없음 (전문 변환은 안 됨)"), fg=COLORS["primary_d"])

    def conv_template(self):
        try:
            c = self._conv_ctx()
        except Exception as e:
            messagebox.showerror("빈 틀", str(e))
            return
        pf = c["cfg"].get("protocol_fields", {})
        fields = {}
        from metatest.generate import _sample_row
        for f in c["layout"]:
            n = f["name"]
            if LY.is_list(f):
                fields[n] = [_sample_row(f.get("fields") or []) for _ in range(2)]
                for i, r in enumerate(fields[n], 1):        # 행마다 조금 다르게
                    for sf in f.get("fields") or []:
                        if sf.get("type", "AN").upper() == "N" and str(r.get(sf["name"], "")).isdigit() and sf["name"] in ("seq",):
                            r[sf["name"]] = str(i)
                continue
            if n in {x.get("count_field") for x in c["layout"] if LY.is_list(x)}:
                continue
            if n == pf.get("txn_id_field"):
                v = "{AUTO}"
            elif n == pf.get("if_id_field"):
                v = c["if_id"]
            elif n == pf.get("msg_type_field"):
                v = pf.get("default_msg_type", "0200")
            elif f.get("response"):
                v = ""
            else:
                vals = [str(x) for x in (f.get("values") or [])]
                v = f.get("example", f.get("default", "" if not vals or "" in vals else vals[0]))
            fields[n] = str(v)
        if c["side"] == "req":
            sample = self._case_sample(c["if_id"])
            fields.update({k: (v if isinstance(v, list) else str(v)) for k, v in sample.items() if k in fields})
        src = self.v_cv_src.get()
        fmt = {"JSON": "json", "XML": "xml", "전문": "fixed"}.get(src, "json")
        if fmt != "fixed" and c["side"] == "req":
            fields = {k: v for k, v in fields.items() if not next((f for f in c["layout"] if f["name"] == k), {}).get("response")}
        if fmt == "fixed" and not c["layout"]:
            messagebox.showinfo("빈 틀", "레이아웃이 없는 인터페이스라 전문 틀은 만들 수 없습니다.")
            return
        self.cv_in.delete("1.0", tk.END)
        self.cv_in.insert("1.0", MF.to_text(fields, fmt, c["layout"], c["enc"], c["root"]))
        self.cv_msg.configure(text="예시값이 들어간 틀입니다. 값을 고친 뒤 [변환 →]을 누르세요. {AUTO} = 거래번호 자동 채번", fg=COLORS["muted"])
        self._conv_check(fields, c)

    def conv_run(self, quiet=False):
        text = self.cv_in.get("1.0", tk.END).rstrip("\n")
        if not text.strip():
            if not quiet:
                messagebox.showinfo("변환", "왼쪽에 JSON, XML 또는 전문을 붙여 넣거나 [빈 틀 만들기]를 누르세요.")
            return
        try:
            c = self._conv_ctx()
        except Exception as e:
            messagebox.showerror("변환", str(e))
            return
        src = {"JSON": "json", "XML": "xml", "전문": "fixed"}.get(self.v_cv_src.get())
        dst_l = self.v_cv_dst.get()
        dst = {"JSON": "json", "XML": "xml", "전문": "fixed"}.get(dst_l, "json")
        guessed = src or MF.guess(text)
        if "fixed" in (guessed, dst) and not c["layout"]:
            self.cv_msg.configure(text="전문(고정길이)으로 읽거나 만들려면 인터페이스에 레이아웃이 있어야 합니다.", fg=COLORS["bad"])
            return
        try:
            out, fields, warn = MF.convert(text, src, dst, c["layout"], c["enc"], c["root"])
        except Exception as e:
            self.cv_msg.configure(text=f"✖ {MF.label(guessed)}(으)로 읽지 못했습니다: {e}", fg=COLORS["bad"])
            return
        if dst_l == "케이스 요청 데이터":
            pf = c["cfg"].get("protocol_fields", {})
            skip = {pf.get("txn_id_field"), pf.get("if_id_field")} | {f["name"] for f in c["layout"] if f.get("response")} | \
                {f.get("count_field") for f in c["layout"] if LY.is_list(f)}
            keep = {k: v for k, v in fields.items() if k not in skip and v != ""}
            if keep.get(pf.get("msg_type_field")) == pf.get("default_msg_type", "0200"):
                keep.pop(pf.get("msg_type_field"))
            out = json.dumps(keep, ensure_ascii=False)
        self.cv_fields = fields
        self.cv_out.delete("1.0", tk.END)
        self.cv_out.insert("1.0", out)
        note = f"{MF.label(guessed)} → {dst_l}" + (" (자동 판별)" if not src else "")
        if dst == "fixed" and dst_l != "케이스 요청 데이터":
            note += f", {len(out.encode(c['enc'], errors='replace'))}바이트"
        bad = self._conv_check(fields, c)
        if bad:
            warn.append(f"레이아웃에 맞지 않는 항목 {bad}개 (아래 표의 빨간 줄)")
        self.cv_msg.configure(text=("⚠ " + " / ".join(warn) + "   ·   " if warn else "✔ ") + note,
                              fg=COLORS["warn"] if warn else COLORS["good"])

    def _conv_check(self, fields, c):
        rows, i = [], 0
        names = set()
        filled = LY.fill_counts(c["layout"], fields) if c["layout"] else fields
        ok_states = ("OK", "응답 항목", "없음 (빈 값으로 감)", "전문에는 안 들어감", "자동 (행 수)")
        for path, f, v in LY.flatten(c["layout"], filled):
            i += 1
            names.add(path.split("[")[0].split(".")[0])
            if LY.is_list(f):
                mx = int(f.get("max", 0) or 0)
                n = int(str(v).rstrip("행") or 0)
                st = f"최대 초과 ({n} > {mx})" if mx and n > mx else "OK"
                rows.append({"_row": i, "항목": "↻ " + f.get("label", f["name"]), "이름": path, "형식": f"반복 (최대 {mx or '-'})",
                             "값": v, "바이트": "", "점검": st})
                continue
            v = "" if v is None else str(v)
            try:
                bl = len(v.encode(c["enc"]))
            except UnicodeEncodeError:
                bl = -1
            typ = f.get("type", "AN").upper()
            st = "응답 항목" if f.get("response") else "OK"
            counts = {x.get("count_field") for x in c["layout"] if LY.is_list(x)}
            if bl < 0:
                st = f"{c['enc']}로 못 바꾸는 글자"
            elif bl > int(f["length"]):
                st = f"자리수 초과 ({bl} > {f['length']})"
            elif typ == "N" and v and not v.lstrip("-").isdigit() and v != "{AUTO}":
                st = "숫자 아님"
            elif f["name"] in counts and f["name"] not in fields:
                st = "자동 (행 수)"
            elif "[" not in path and f["name"] not in fields and not f.get("response"):
                st = "없음 (빈 값으로 감)"
            rows.append({"_row": i, "항목": f.get("label", f["name"]), "이름": path, "형식": f"{'숫자' if typ == 'N' else '글자'} {f['length']}",
                         "값": v, "바이트": max(bl, 0), "점검": st})
        for k, v in fields.items():
            if k not in names:
                i += 1
                rows.append({"_row": i, "항목": "", "이름": k, "형식": "레이아웃에 없음", "값": v if not isinstance(v, list) else f"{len(v)}행",
                             "바이트": "", "점검": "전문에는 안 들어감"})
        self._cv_bad = sum(1 for r in rows if r["점검"] not in ok_states)
        self.grid_cv.load(["항목", "이름", "형식", "값", "바이트", "점검"], rows,
                          {"항목": 120, "이름": 170, "형식": 110, "값": 230, "바이트": 60, "점검": 200},
                          lambda r: "ok" if r["점검"] == "OK" else ("warn" if r["점검"] in ok_states else "bad"))
        return self._cv_bad

    def conv_swap(self):
        out = self.cv_out.get("1.0", tk.END).rstrip("\n")
        if not out.strip():
            return
        self.cv_in.delete("1.0", tk.END)
        self.cv_in.insert("1.0", out)
        self.v_cv_src.set({"케이스 요청 데이터": "JSON"}.get(self.v_cv_dst.get(), self.v_cv_dst.get()))

    def conv_copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.cv_out.get("1.0", tk.END).rstrip("\n"))
        self.cv_msg.configure(text="결과를 복사했습니다 (Ctrl+V로 붙여 넣기).", fg=COLORS["good"])

    def _conv_need(self):
        if not self.cv_fields:
            self.conv_run()
        if not self.cv_fields:
            return None
        return self._conv_ctx()

    def conv_to_case(self):
        c = self._conv_need()
        if not c:
            return
        pf = c["cfg"].get("protocol_fields", {})
        skip = {pf.get("txn_id_field"), pf.get("if_id_field")} | {f["name"] for f in c["layout"] if f.get("response")} | \
            {f.get("count_field") for f in c["layout"] if LY.is_list(f)}
        data = {k: v for k, v in self.cv_fields.items() if k not in skip and v != ""}
        kind = "EAI" if "EAI" in c["if_id"].upper() else "FEP"
        init = {"TC ID": self._next_id(DB.SHEET_CASES), "테스트 단계": "연계", "구분": kind, "인터페이스 ID": c["if_id"],
                "시나리오 유형": "정상", "수행 결과": "미수행", "기대 응답코드": "00",
                "요청 데이터": json.dumps(data, ensure_ascii=False), "테스트 내용": "입력 만들기·변환에서 만든 요청"}
        self._dialog(DB.SHEET_CASES, None, init, "테스트 케이스 – 새 줄 (변환한 값)")

    def conv_to_single(self):
        c = self._conv_need()
        if not c:
            return
        self.v_if.set(c["if_id"])
        self.show_page("single")
        self._single_reload(prefill={k: v for k, v in self.cv_fields.items() if v != ""})
        self.single_verdict.configure(text="변환한 값을 채웠습니다. 확인 후 '보내기'를 누르세요.", fg=COLORS["primary_d"])

    def _single_show(self, parts):
        for text, tag in parts:
            self.single_out.insert(tk.END, text, tag)
        self.single_out.see(tk.END)

    # ================================================================== 📊 결과·로그
    def _page_results(self, p):
        self.page_title(p, "결과·로그", "실행할 때마다 기록이 남습니다. 실패한 거래는 거래번호로 전문 로그와 원장(서버 기록)을 찾아 원인을 봅니다.", "tab_result")
        top = ttk.Frame(p)
        top.pack(fill=tk.X)
        ttk.Label(top, text="거래번호").pack(side=tk.LEFT)
        ttk.Entry(top, textvariable=self.v_txn, width=24).pack(side=tk.LEFT, padx=4)
        tip(ttk.Button(top, text="전문 로그 찾기", style="Primary.TButton", command=lambda: self.log_search(self.v_txn.get())),
            "서버 로그에서 이 거래의 모든 줄을 모아 봅니다").pack(side=tk.LEFT)
        tip(ttk.Button(top, text="원장 확인", command=lambda: self.ledger_lookup(self.v_txn.get())),
            "이 거래가 서버 기록에 어떤 상태로 남았는지 (샘플 서버만)").pack(side=tk.LEFT, padx=4)
        a = ttk.Frame(top)
        self.advanced(a, side=tk.LEFT)
        tip(ttk.Button(a, text="원장 현황", command=lambda: self._http_get("/ledger", "원장 상태별 건수")), "상태별 건수").pack(side=tk.LEFT)
        tip(ttk.Button(a, text="기관 대사", command=self.recon), "FEP 원장과 가상 기관 원장을 하나씩 비교").pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="결과 폴더", command=lambda: self.open_path(ROOT / "results")).pack(side=tk.RIGHT)
        ttk.Button(top, text="부하 스크립트 폴더", command=lambda: self.open_path(LOAD_DIR)).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="로그 폴더", command=lambda: self.open_path(SERVER_DIR / "logs")).pack(side=tk.RIGHT, padx=4)
        pw = ttk.PanedWindow(p, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, pady=8)
        lf = ttk.Frame(pw)
        pw.add(lf, weight=2)
        ttk.Label(lf, text="실행 기록 (최신이 위)", font=(self.fam, 11, "bold")).pack(anchor="w")
        self.grid_runs = Grid(lf, self.fam, height=12)
        self.grid_runs.pack(fill=tk.BOTH, expand=True)
        self.grid_runs.tree.bind("<<TreeviewSelect>>", lambda e: self._show_run())
        self.res_view = ScrolledText(pw, font=(self.mono, 10))
        pw.add(self.res_view, weight=3)
        for tag, color in (("ok", COLORS["good"]), ("err", COLORS["bad"]), ("warn", COLORS["warn"]), ("h", COLORS["primary_d"])):
            self.res_view.tag_configure(tag, foreground=color)
        self.res_view.tag_configure("h", font=(self.mono, 11, "bold"))

    def results_refresh(self):
        if not hasattr(self, "grid_runs"):
            return
        rows = self.db.runs(200, self.st.get("group"))
        for r in rows:
            r["작업"] = JOB_NAMES.get(r["작업"], r["작업"])
            r["시작"] = (r["시작"] or "")[5:16]
        self.grid_runs.load(["시작", "작업", "결과", "그룹", "대상 서버"], rows,
                            {"시작": 110, "작업": 130, "결과": 85, "그룹": 140, "대상 서버": 140},
                            lambda r: "bad" if r["결과"] == "실패 있음" else ("ok" if r["결과"] == "완료" else "warn"))

    def _show_run(self):
        sel = self.grid_runs.selected()
        if not sel:
            return
        r = next((x for x in self.db.runs(500) if x["_row"] == sel[0]), None)
        if not r:
            return
        path = r.get("보고서")
        if path and not Path(path).is_absolute():
            path = ROOT / path
        if path and Path(path).exists():
            self.view(Path(path).name, Path(path).read_text(encoding="utf-8"), switch=False)
        else:
            self.view("실행 요약", json.dumps(json.loads(r.get("요약") or "{}"), ensure_ascii=False, indent=1), switch=False)

    def view(self, title, text, switch=True):
        if switch:
            self.show_page("results")
        self.res_view.delete("1.0", tk.END)
        self.res_view.insert(tk.END, f"### {title}\n\n", "h")
        for ln in text.splitlines():
            tag = None
            if re.search(r"실패|불일치|BURST_DOUBLE|오류", ln):
                tag = "err"
            elif re.search(r"성공|일치|BURST_OK", ln):
                tag = "ok"
            elif re.search(r"TIMEOUT|UNKNOWN|INST-TO|DROP", ln):
                tag = "warn"
            elif ln.startswith(("#", "---")):
                tag = "h"
            self.res_view.insert(tk.END, ln + "\n", tag)

    def export_load(self):
        def done(code):
            if code == 0 and LOAD_DIR.exists():
                files = sorted(x.name for x in LOAD_DIR.iterdir() if x.is_file())
                self.log("GUI", f"부하 스크립트 {len(files)}개: {LOAD_DIR}")
                self.open_path(LOAD_DIR)
            elif code != 0:
                messagebox.showwarning("부하 스크립트", "스크립트를 만들지 못했습니다. 아래 '실행 출력 보기'에서 이유를 확인하세요.")
        self.run_job("export-load", ["--out-dir", str(LOAD_DIR)], False, on_done=done)

    def open_path(self, p):
        p = Path(p)
        if not p.exists():
            messagebox.showinfo("없음", f"아직 없습니다: {p}")
            return
        if WIN:
            os.startfile(str(p))
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])

    def log_search(self, txn):
        txn = (txn or "").strip()
        if not txn:
            messagebox.showinfo("거래번호", "거래번호를 입력하세요 (1건 보내기 뒤에는 자동으로 채워짐)")
            return
        self.v_txn.set(txn)
        out = []
        files = sorted(glob.glob(str(SERVER_DIR / "logs" / "*.log")))
        for f in files:
            with open(f, encoding="utf-8", errors="replace") as fh:
                hits = [ln.rstrip() for ln in fh if txn in ln]
            if hits:
                out += [f"--- {Path(f).name} ({len(hits)}줄)"] + hits[-200:] + [""]
        if not files:
            out.append(f"로그 파일이 없습니다: {SERVER_DIR / 'logs'} (샘플 서버만 로그 파일을 남깁니다)")
        elif not out:
            out.append("일치하는 줄이 없습니다. 로그는 1~2초 늦게 기록되니 잠시 뒤 다시 찾아 보세요.")
        out.append("읽는 순서: IN(도구→FEP) → INST-REQ(FEP→기관) → INST-RES(기관→FEP) → OUT(FEP→도구)")
        self.view(f"전문 로그 {txn}", "\n".join(out))

    def _http_get(self, path, title):
        srv = self.st.get("server") or {}
        host, port = srv.get("호스트") or "127.0.0.1", srv.get("HTTP 포트") or 9102

        def work():
            try:
                with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=5) as r:
                    body = json.dumps(json.loads(r.read().decode()), ensure_ascii=False, indent=1)
            except Exception as e:
                body = f"조회 실패: {e}\n(원장 조회는 샘플 서버만 됩니다. 서버가 켜져 있는지 확인)"
            self.ui(lambda: self.view(title, body))
        self.bg(work)

    def ledger_lookup(self, txn):
        txn = (txn or "").strip()
        if not txn:
            messagebox.showinfo("거래번호", "거래번호를 입력하세요")
            return
        self.v_txn.set(txn)
        self._http_get(f"/ledger/{urllib.request.quote(txn)}", f"원장 {txn}  (APPROVED 승인 / REJECTED 거절 / CANCELLED 취소 / "
                                                                f"UNKNOWN 결과 모름 / PENDING 처리 중)")

    def recon(self):
        script = SERVER_DIR / "tools" / "recon.py"
        kind = (self.st.get("server") or {}).get("종류")
        self.toggle_console(True)
        if kind == DB.SERVER_KINDS[1]:
            tmp = Path(tempfile.mkdtemp(prefix="recon_"))
            self.run_cmd("docker", ["docker", "compose", "cp", "fep:/app/data/.", str(tmp)], SERVER_DIR,
                         lambda p, code: code == 0 and self.run_cmd("대사", [sys.executable, str(script), str(tmp)], ROOT))
        elif kind == DB.SERVER_KINDS[0]:
            self.run_cmd("대사", [sys.executable, str(script), str(SERVER_DIR / "data")], ROOT)
        else:
            self.log("GUI", "기관 대사는 샘플 서버에서만 됩니다")

    # ================================================================== ❓ 도움말·챗봇
    def _page_help(self, p):
        nb = ttk.Notebook(p)
        nb.pack(fill=tk.BOTH, expand=True)
        self.help_nb = nb
        h = ttk.Frame(nb, padding=10)
        c = ttk.Frame(nb, padding=10)
        nb.add(h, text="도움말")
        nb.add(c, text="💬 챗봇에게 묻기")
        top = ttk.Frame(h)
        top.pack(fill=tk.X)
        self.v_hsearch = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.v_hsearch, width=40, font=(self.fam, 12))
        e.pack(side=tk.LEFT)
        e.bind("<Return>", lambda ev: self._help_search())
        ttk.Button(top, text="찾기", style="Primary.TButton", command=self._help_search).pack(side=tk.LEFT, padx=6)
        pw = ttk.PanedWindow(h, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, pady=8)
        self.help_list = tk.Listbox(pw, width=26, font=(self.fam, 12), activestyle="none", selectbackground=COLORS["primary"])
        pw.add(self.help_list, weight=1)
        for _, title, _, _ in helpdocs.TOPICS:
            self.help_list.insert(tk.END, "  " + title)
        self.help_list.bind("<<ListboxSelect>>", lambda e: self.help_list.curselection() and self._help_show(self.help_list.curselection()[0]))
        self.help_view = ScrolledText(pw, font=(self.fam, 12), wrap=tk.WORD, padx=12, pady=10)
        pw.add(self.help_view, weight=4)
        self.help_view.tag_configure("title", font=(self.fam, 16, "bold"), foreground=COLORS["primary_d"])
        self.help_view.tag_configure("mark", background="#fff59d")
        self.help_list.selection_set(0)
        self._help_show(0)
        self._build_chat(c)

    def _help_show(self, idx, words=()):
        _, title, _, body = helpdocs.TOPICS[idx]
        v = self.help_view
        v.configure(state=tk.NORMAL)
        v.delete("1.0", tk.END)
        v.insert(tk.END, title + "\n\n", "title")
        v.insert(tk.END, body.strip() + "\n")
        for w in words:
            start = "1.0"
            while True:
                pos = v.search(w, start, tk.END, nocase=True)
                if not pos:
                    break
                v.tag_add("mark", pos, f"{pos}+{len(w)}c")
                start = f"{pos}+{len(w)}c"
        v.configure(state=tk.DISABLED)

    def _help_search(self):
        hits, words = search_help(self.v_hsearch.get(), n=1)
        if not hits:
            messagebox.showinfo("도움말", "맞는 항목을 찾지 못했습니다. 챗봇에게 물어보세요.")
            return
        idx = [t[0] for t in helpdocs.TOPICS].index(hits[0][1])
        self.help_list.selection_clear(0, tk.END)
        self.help_list.selection_set(idx)
        self.help_list.see(idx)
        self._help_show(idx, words)

    def show_help(self, topic_id):
        idx = [t[0] for t in helpdocs.TOPICS].index(topic_id)
        self.show_page("help")
        self.help_nb.select(0)
        self.help_list.selection_clear(0, tk.END)
        self.help_list.selection_set(idx)
        self.help_list.see(idx)
        self._help_show(idx)

    def _build_chat(self, t):
        ok, _ = ai_available()
        opt = ttk.Frame(t)
        opt.pack(fill=tk.X)
        self.v_ai = tk.BooleanVar(value=ok)
        tip(ttk.Checkbutton(opt, text="Claude AI로 답하기", variable=self.v_ai, command=self._chat_mode_label),
            "pip install anthropic 후 'ant auth login' 또는 환경변수 ANTHROPIC_API_KEY 설정이 필요합니다. 안 되면 도움말 검색으로 답합니다").pack(side=tk.LEFT)
        a = ttk.Frame(opt)
        self.advanced(a, side=tk.LEFT)
        ttk.Label(a, text="  모델").pack(side=tk.LEFT, padx=(8, 4))
        ttk.Entry(a, textvariable=self.v_model, width=18).pack(side=tk.LEFT)
        self.v_ctx = tk.BooleanVar(value=False)
        tip(ttk.Checkbutton(opt, text="최근 실행 출력 같이 보내기", variable=self.v_ctx),
            "실행 출력 마지막 40줄을 질문에 붙입니다 (오류 원인을 물을 때). AI 모드에서만 외부로 전송됩니다").pack(side=tk.LEFT, padx=14)
        self.lbl_chatmode = tk.Label(opt, text="", font=(self.fam, 10, "bold"))
        self.lbl_chatmode.pack(side=tk.RIGHT)
        self._chat_mode_label()
        self.chat_view = ScrolledText(t, font=(self.fam, 12), wrap=tk.WORD, padx=10, pady=8, height=14)
        self.chat_view.pack(fill=tk.BOTH, expand=True, pady=8)
        self.chat_view.tag_configure("me", foreground="white", background=COLORS["primary"], lmargin1=260, lmargin2=260, rmargin=8,
                                     spacing1=4, spacing3=4, font=(self.fam, 12, "bold"))
        self.chat_view.tag_configure("bot", foreground=COLORS["ink"], background="#eceff1", lmargin1=8, lmargin2=8, rmargin=160,
                                     spacing1=4, spacing3=4)
        self.chat_view.tag_configure("meta", foreground=COLORS["muted"], font=(self.fam, 9))
        self._chat_add("bot", helpdocs.FAQ_INTRO, "도움말 챗봇")
        q = ttk.Frame(t)
        q.pack(fill=tk.X)
        ttk.Label(q, text="자주 묻는 질문:", style="Hint.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        for s in ("대사가 뭐야?", "기능 테스트 결과 읽는 법", "포트가 닫힘으로 나와", "불명이 나왔어", "TIMEOUT도 결함이야?"):
            ttk.Button(q, text=s, command=lambda s=s: (self.v_chat.set(s), self.chat_send())).pack(side=tk.LEFT, padx=(0, 6))
        bar = ttk.Frame(t)
        bar.pack(fill=tk.X, pady=(8, 0))
        self.v_chat = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.v_chat, font=(self.fam, 12))
        ent.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ent.bind("<Return>", lambda e: self.chat_send())
        ttk.Button(bar, text="보내기", style="Primary.TButton", command=self.chat_send).pack(side=tk.LEFT, padx=6)
        ttk.Button(bar, text="대화 지우기", command=self._chat_clear).pack(side=tk.LEFT)

    def _chat_mode_label(self):
        if self.v_ai.get():
            ok, why = ai_available()
            self.lbl_chatmode.configure(text=f"● Claude AI ({why})" if ok else f"● 도움말 검색으로 답함 – {why}",
                                        fg=COLORS["good"] if ok else COLORS["warn"])
        else:
            self.lbl_chatmode.configure(text="● 도움말 검색 모드 (인터넷 불필요)", fg=COLORS["primary_d"])

    def _chat_add(self, who, text, meta=""):
        v = self.chat_view
        if meta:
            v.insert(tk.END, meta + "\n", "meta")
        v.insert(tk.END, text.strip() + "\n", who)
        v.insert(tk.END, "\n")
        v.see(tk.END)

    def _chat_clear(self):
        self.chat_hist = []
        self.chat_view.delete("1.0", tk.END)
        self._chat_add("bot", helpdocs.FAQ_INTRO, "도움말 챗봇")

    def chat_send(self):
        q = self.v_chat.get().strip()
        if not q:
            return
        self.v_chat.set("")
        self._chat_add("me", q, "나")
        if not self.v_ai.get():
            self._chat_add("bot", offline_answer(q), "도움말 검색")
            return
        ctx = ""
        if self.v_ctx.get():
            ctx = "\n\n[최근 실행 출력]\n" + "\n".join(self.console.get("1.0", tk.END).strip().splitlines()[-40:])
        s = self.st.get("summary") or {}
        state = (f"[현재 상태] 대상 서버: {(self.st.get('server') or {}).get('이름')} ({self.st.get('ready')}), "
                 f"실행 중: {self.st.get('job') or '없음'}, 케이스 성공 {s.get('성공')} 실패 {s.get('실패')} 미수행 {s.get('미수행')}, "
                 f"열린 결함 {s.get('열린 결함')}, 지금 화면: {self.s.get('page')}")
        self.chat_hist.append({"role": "user", "content": f"{q}\n\n{state}{ctx}"})
        self.chat_view.insert(tk.END, "답변 작성 중…\n", "meta")
        self.chat_view.see(tk.END)
        model = self.v_model.get().strip() or DEFAULT_MODEL
        self._save_settings()
        self.bg(self._chat_ai, list(self.chat_hist[-12:]), model, q)

    def _chat_ai(self, history, model, q):
        try:
            import anthropic
            client = anthropic.Anthropic()
            req = dict(model=model, max_tokens=4000, output_config={"effort": "low"},
                       system=[{"type": "text", "text": chatbot_system(ROOT), "cache_control": {"type": "ephemeral"}}],
                       messages=history)
            try:
                resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **req)
            except TypeError:      # 오래된 SDK
                resp = client.messages.create(**req)
            if resp.stop_reason == "refusal":
                answer = "이 질문에는 답할 수 없습니다. 테스트 도구 사용법이나 테스트 방법으로 다시 물어봐 주세요."
            else:
                answer = "".join(b.text for b in resp.content if b.type == "text").strip() or "(빈 답변)"
            self.chat_hist.append({"role": "assistant", "content": answer})
            meta = f"Claude ({model})"
        except Exception as e:
            if self.chat_hist and self.chat_hist[-1]["role"] == "user":
                self.chat_hist.pop()
            answer = offline_answer(q)
            meta = f"도움말 검색 (AI 연결 실패: {type(e).__name__}: {str(e)[:120]})"
        self.ui(lambda: self._chat_reply(answer, meta))

    def _chat_reply(self, answer, meta):
        v = self.chat_view
        pos = v.search("답변 작성 중…", "end", "1.0", backwards=True)
        if pos:
            v.delete(pos, f"{pos} lineend+1c")
        self._chat_add("bot", answer, meta)

    # ================================================================== 종료
    def _on_close(self):
        running = [n for n, p in self.servers_running.items() if p.alive()]
        if running:
            ans = messagebox.askyesnocancel("종료", f"이 프로그램에서 켠 서버({', '.join(running)})를 끌까요?\n아니요 = 서버는 계속 실행")
            if ans is None:
                return
            if ans:
                for n in running:
                    self.servers_running[n].stop()
        if self.job and self.job.alive():
            self.job.stop()
        self._save_settings()
        self.db.close()
        self.destroy()


def main():
    os.chdir(ROOT)
    App().mainloop()


if __name__ == "__main__":
    main()
