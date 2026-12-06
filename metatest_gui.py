"""metatest 테스트 통제 GUI.

서버 기동·중지(로컬 jar / 도커 / 파이썬 모의 서버), 장애·결함 주입, 툴 명령 실행, 단건 전문 송신,
결과 보고서·전문 로그·원장 조회, 도움말과 도움말 챗봇을 한 창에서 한다.

실행:  python metatest_gui.py      (Windows: gui.bat 더블클릭)
필요:  파이썬 3.10+ (tkinter 포함, Windows 기본 설치에 들어 있음), openpyxl, PyYAML
선택:  pip install anthropic  → 챗봇이 Claude로 답한다 (ant auth login 또는 ANTHROPIC_API_KEY 필요). 없으면 도움말 검색으로 답한다.
"""
import asyncio
import glob
import json
import os
import queue
import re
import shutil
import socket
import subprocess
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

SERVER_DIR = ROOT / "sample-server"
JAR = SERVER_DIR / "target" / "sample-fep-server.jar"
SETTINGS = ROOT / "gui_settings.json"
WIN = os.name == "nt"
DEFAULT_MODEL = "claude-opus-5-5"

MODES = ["샘플 서버 (로컬 jar)", "샘플 서버 (도커)", "파이썬 모의 서버"]
ENDPOINTS = [  # (표시 이름, 포트, 관리 포트 여부, 설명)
    ("FEP 전문", 9100, False, "테스트 전문을 받는 곳"),
    ("FEP 관리", 9101, True, "장애 주입 명령을 받는 곳"),
    ("EAI·조회 HTTP", 9102, False, "EAI(JSON) 거래, 원장 조회"),
    ("가상 기관", 9200, False, "FEP가 전문을 넘기는 상대 (샘플 서버만)"),
    ("기관 관리", 9201, True, "기관 쪽 장애 주입 (샘플 서버만)"),
]
FEP_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "BUGDUP", "RACEDUP", "STATUS"]
INST_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "STATUS"]
CMD_HELP = {
    "NORMAL": "정상으로 되돌림 (연습 후 꼭 누르기)", "DOWN": "포트 닫기 = 회선 단절", "UP": "포트 다시 열기",
    "BLACKHOLE": "받기만 하고 응답 안 함 = 프로세스 멈춤", "DROPREPLY": "처리 후 응답 직전 연결 끊기",
    "BUGDUP": "결함 흉내: 원장에 2번 기록", "RACEDUP": "결함 흉내: 중복 체크에 틈", "STATUS": "현재 상태 확인",
}
COLORS = {"primary": "#1565c0", "primary_d": "#0d47a1", "good": "#2e7d32", "good_d": "#1b5e20", "bad": "#c62828",
          "bad_d": "#8e0000", "warn": "#ef6c00", "muted": "#757575", "banner": "#e3f2fd", "ink": "#263238",
          "tip": "#fffde7", "off": "#9e9e9e"}


def child_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def port_open(host, port, timeout=0.5):
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


def admin_send(host, port, command, timeout=5):
    with socket.create_connection((host, port), timeout) as s:
        s.sendall((command + "\n").encode())
        s.settimeout(timeout)
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
    return data.decode("utf-8", "replace").strip()


class Proc:
    """서브프로세스 하나. 출력은 줄 단위로 큐에 넣는다."""

    def __init__(self, name, args, cwd, out_q, on_exit=None):
        self.name, self.out_q, self.on_exit = name, out_q, on_exit
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WIN else 0
        self.p = subprocess.Popen(args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, env=child_env(), creationflags=flags)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for raw in iter(self.p.stdout.readline, b""):
            self.out_q.put((self.name, raw.decode("utf-8", "replace").rstrip()))
        code = self.p.wait()
        self.out_q.put((self.name, f"--- 종료 (코드 {code}) ---"))
        if self.on_exit:
            self.on_exit(self, code)

    def alive(self):
        return self.p.poll() is None

    def stop(self):
        if self.alive():
            self.p.terminate()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill()


class Tip:
    """마우스를 올리면 설명 말풍선을 띄운다."""

    def __init__(self, widget, text):
        self.w, self.text, self.win, self.job = widget, text, None, None
        widget.bind("<Enter>", self._sched, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _sched(self, _):
        self.job = self.w.after(450, self._show)

    def _show(self):
        if self.win:
            return
        x, y = self.w.winfo_rootx() + 12, self.w.winfo_rooty() + self.w.winfo_height() + 4
        self.win = tk.Toplevel(self.w)
        self.win.wm_overrideredirect(True)
        self.win.wm_geometry(f"+{x}+{y}")
        tk.Label(self.win, text=self.text, justify=tk.LEFT, bg=COLORS["tip"], relief=tk.SOLID, bd=1,
                 wraplength=420, padx=8, pady=6).pack()

    def _hide(self, _=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.win:
            self.win.destroy()
            self.win = None


# ---------------------------------------------------------------------- 도움말 검색 (챗봇 오프라인 모드)
_STOP = ("은", "는", "이", "가", "을", "를", "에", "에서", "의", "로", "으로", "와", "과", "도", "좀", "뭐야", "뭐예요", "뭔가요",
         "무엇", "어떻게", "알려줘", "알려주세요", "해줘", "하나요", "인가요", "나와", "나왔어", "돼", "되나요", "왜", "요")


def _words(text):
    out = []
    for w in re.findall(r"[0-9A-Za-z_\-%]+|[가-힣]+", text):
        if w in _STOP:
            continue
        for suf in sorted(_STOP, key=len, reverse=True):
            if len(w) > len(suf) + 1 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        if len(w) >= 2 or w.isdigit():
            out.append(w.lower())
    return out


def _bigrams(text):
    t = re.sub(r"\s+", "", text.lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def search_help(query, n=3):
    qw = _words(query)
    qb = _bigrams(query)
    scored = []
    for tid, title, kw, body in helpdocs.TOPICS:
        low_kw, low_title, low_body = kw.lower(), title.lower(), body.lower()
        s = 0.0
        for w in qw:
            if w in low_kw:
                s += 3
            if w in low_title:
                s += 2
            s += min(low_body.count(w), 4) * 0.7
        s += 0.15 * len(qb & _bigrams(kw + title))
        scored.append((s, tid, title, body))
    scored.sort(key=lambda x: -x[0])
    return [x for x in scored[:n] if x[0] > 0.5], qw


def offline_answer(query):
    hits, qw = search_help(query)
    if not hits:
        return ("도움말에서 맞는 내용을 찾지 못했습니다. 다른 말로 물어보거나 '? 도움말' 탭의 목록을 봐 주세요.\n"
                "예) '대사', '타임아웃', '포트 닫힘', '불명', '동시 발사'")
    terms = next(b for t, _, _, b in helpdocs.TOPICS if t == "terms")
    defs = [ln for ln in terms.splitlines() if ln.startswith("- ") and any(w in ln.split(":", 1)[0].lower() for w in qw)]
    if defs and re.search(r"뭐|무엇|뜻|의미|란\b|이란", query):
        rest = [h[2] for h in hits if h[1] != "terms"]
        return ("[용어 사전]\n" + "\n".join(defs[:3]) + ("\n\n관련 항목: " + ", ".join(rest) if rest else ""))
    _, tid, title, body = hits[0]
    lines = body.strip().splitlines()
    picked = [ln for ln in lines if any(w in ln.lower() for w in qw)]
    if not picked or len(picked) > 14:
        picked = lines[:14]
    ans = f"[{title}]\n" + "\n".join(picked)
    if len(lines) > len(picked):
        ans += f"\n\n→ 전체 내용은 '? 도움말' 탭의 '{title}'에 있습니다."
    if len(hits) > 1:
        ans += "\n관련 항목: " + ", ".join(h[2] for h in hits[1:])
    return ans


def chatbot_system():
    parts = [
        "너는 카드사 대내외 인터페이스(FEP·EAI) 테스트 도구 'metatest'의 도움말 챗봇이다.",
        "사용자는 QA를 처음 하는 사람이다. 한국어로, 쉬운 말로, 짧게(보통 10줄 이내) 답한다. 전문 용어는 처음 나올 때 풀어 쓴다.",
        "아래 도움말과 README를 근거로 답하고, 화면에서 어느 탭의 어느 버튼을 누르면 되는지 구체적으로 알려 준다.",
        "근거에 없는 내용은 일반적인 카드사 FEP·EAI 테스트 관행으로 답하되 '일반적인 경우'라고 밝힌다. 모르면 모른다고 한다.",
        "샘플 서버의 응답코드·규칙은 가정값이므로 실제 프로젝트에서는 기관 규격을 따르라고 필요할 때 덧붙인다.",
        "", "# 도움말", helpdocs.all_text(),
    ]
    for p in (ROOT / "README.md", SERVER_DIR / "README.md"):
        try:
            parts += ["", f"# {p.relative_to(ROOT)}", p.read_text(encoding="utf-8")]
        except OSError:
            pass
    return "\n".join(parts)


def ai_available():
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False, "anthropic 패키지 없음 (pip install anthropic)"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True, "API 키 사용"
    home = Path.home()
    for p in (home / ".config" / "anthropic", Path(os.environ.get("APPDATA", str(home))) / "anthropic"):
        if p.exists():
            return True, "ant auth login 프로필 사용"
    return False, "인증 정보 없음 (ant auth login 또는 ANTHROPIC_API_KEY)"


# ---------------------------------------------------------------------- 엑셀에서 인터페이스·예시값 읽기
def read_excel_hints(path):
    """{'ids': [(id, 이름)], 'samples': {id: {필드: 값}}}. 읽지 못하면 빈 값."""
    out = {"ids": [], "samples": {}}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return out

    def table(name, key):
        if name not in wb.sheetnames:
            return []
        rows = list(wb[name].iter_rows(values_only=True))
        for i, r in enumerate(rows[:40]):
            hdr = [str(c).strip() if c is not None else "" for c in (r or ())]
            if key in hdr:
                return [dict(zip(hdr, rr)) for rr in rows[i + 1:]]
        return []
    try:
        for r in table("인터페이스목록", "인터페이스 ID"):
            iid = str(r.get("인터페이스 ID") or "").strip()
            if iid and not iid.startswith("["):
                out["ids"].append((iid, str(r.get("인터페이스명") or "")))
        for r in table("테스트케이스", "TC ID"):
            iid, req = str(r.get("인터페이스 ID") or "").strip(), r.get("요청 데이터")
            if not iid or not req:
                continue
            try:
                d = json.loads(str(req))
            except ValueError:
                continue
            if not isinstance(d, dict) or "_mode" in d or "test_flag" in d:
                continue
            if iid not in out["samples"] or str(r.get("시나리오 유형", "")) == "정상":
                out["samples"][iid] = {k: v for k, v in d.items() if not k.startswith("_")}
    finally:
        wb.close()
    return out


# ====================================================================== 메인 창
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("metatest 테스트 통제 – FEP·EAI 인터페이스 테스트")
        self.geometry("1260x880")
        self.minsize(1040, 720)
        self._setup_style()
        self.out_q = queue.Queue()
        self.ui_q = queue.Queue()
        self.servers = {}
        self.test_proc = None
        self.last_txn = None
        self.cur = None
        self.excel_hints = {"ids": [], "samples": {}}
        self.form_vars, self.form_meta = {}, []
        self.chat_hist = []
        self.s = self._load_settings()

        self.v_cfg = tk.StringVar(value=self.s.get("config", str(ROOT / "config.sample-server.yaml")))
        self.v_xlsx = tk.StringVar(value=self.s.get("excel", str(ROOT / "samples" / "예시_테스트.xlsx")))
        self.v_mode = tk.StringVar(value=self.s.get("mode", MODES[0]))
        self.v_host = tk.StringVar(value=self.s.get("host", "127.0.0.1"))
        self.v_txn = tk.StringVar()
        self.v_model = tk.StringVar(value=self.s.get("model") or DEFAULT_MODEL)

        self.host, self.mode = self.v_host.get(), self.v_mode.get()   # 상태 확인 스레드용 사본 (tk 변수는 메인 스레드에서만)
        self.v_host.trace_add("write", lambda *_: setattr(self, "host", self.v_host.get()))
        self.v_mode.trace_add("write", lambda *_: setattr(self, "mode", self.v_mode.get()))

        self._build_top()
        pw = ttk.PanedWindow(self, orient=tk.VERTICAL)
        pw.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.nb = ttk.Notebook(pw)
        pw.add(self.nb, weight=4)
        self._tab_server()
        self._tab_fault()
        self._tab_test()
        self._tab_single()
        self._tab_results()
        self._tab_help()
        self._tab_chat()
        self._build_console(pw)
        self.tab_index = {name: i for i, name in enumerate(["server", "fault", "test", "single", "results", "help", "chat"])}

        self.after(100, self._drain)
        self.after(300, self._reload_excel_hints)
        threading.Thread(target=self._status_loop, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ 모양
    def _setup_style(self):
        fams = set(tkfont.families(self))
        fam = next((f for f in ("맑은 고딕", "Malgun Gothic", "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR") if f in fams),
                   tkfont.nametofont("TkDefaultFont").actual("family"))
        self.fam = fam
        self.mono = next((f for f in ("D2Coding", "Consolas", "NanumGothicCoding", "DejaVu Sans Mono") if f in fams), "Courier")
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=fam, size=11)
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", font=(fam, 11))
        st.configure("TButton", padding=(10, 5))
        st.configure("TNotebook.Tab", padding=(16, 7), font=(fam, 11, "bold"))
        st.map("TNotebook.Tab", background=[("selected", COLORS["banner"])], foreground=[("selected", COLORS["primary_d"])])
        for nm, c, d in (("Primary", "primary", "primary_d"), ("Good", "good", "good_d"), ("Danger", "bad", "bad_d")):
            st.configure(f"{nm}.TButton", background=COLORS[c], foreground="white", font=(fam, 11, "bold"), padding=(12, 6))
            st.map(f"{nm}.TButton", background=[("active", COLORS[d]), ("disabled", COLORS["off"])])
        st.configure("Card.TLabelframe", padding=10)
        st.configure("Card.TLabelframe.Label", font=(fam, 12, "bold"), foreground=COLORS["primary_d"])
        st.configure("Banner.TFrame", background=COLORS["banner"])
        st.configure("BTitle.TLabel", background=COLORS["banner"], foreground=COLORS["primary_d"], font=(fam, 14, "bold"))
        st.configure("BDesc.TLabel", background=COLORS["banner"], foreground=COLORS["ink"], font=(fam, 11))
        st.configure("Hint.TLabel", foreground=COLORS["muted"], font=(fam, 10))

    def banner(self, parent, title, desc, topic):
        f = ttk.Frame(parent, style="Banner.TFrame", padding=(12, 8))
        f.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(f, text=title, style="BTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(f, text="? 이 화면 도움말", command=lambda: self.show_help(topic)).pack(side=tk.RIGHT)
        ttk.Label(f, text=desc, style="BDesc.TLabel", wraplength=720, justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(14, 8))
        return f

    def tip(self, w, text):
        Tip(w, text)
        return w

    # ------------------------------------------------------------------ 공통
    def _load_settings(self):
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        d = {"config": self.v_cfg.get(), "excel": self.v_xlsx.get(), "mode": self.v_mode.get(), "host": self.v_host.get(),
             "model": self.v_model.get(), "single_if": self.s.get("single_if", "")}
        try:
            SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _build_top(self):
        f = ttk.Frame(self, padding=(8, 8, 8, 6))
        f.pack(fill=tk.X)
        ttk.Label(f, text="설정 파일").grid(row=0, column=0, sticky="w")
        self.tip(ttk.Entry(f, textvariable=self.v_cfg), "접속 정보·전문 레이아웃·장애 시나리오가 적힌 설정 파일 (.yaml)"
                 ).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(f, text="찾기", command=lambda: self._pick(self.v_cfg, [("설정", "*.yaml *.yml *.json")])).grid(row=0, column=2)
        ttk.Label(f, text="테스트 엑셀").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.tip(ttk.Entry(f, textvariable=self.v_xlsx), "테스트 케이스·결함관리대장 등이 든 엑셀. 테스트 결과가 이 파일에 채워진다 (백업 자동 생성)"
                 ).grid(row=1, column=1, sticky="ew", padx=4, pady=(4, 0))
        ttk.Button(f, text="찾기", command=lambda: self._pick(self.v_xlsx, [("엑셀", "*.xlsx")])).grid(row=1, column=2, pady=(4, 0))
        ttk.Label(f, text="대상 서버").grid(row=0, column=3, sticky="e", padx=(14, 4))
        cb = ttk.Combobox(f, textvariable=self.v_mode, values=MODES, state="readonly", width=22)
        cb.grid(row=0, column=4, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._mode_changed())
        self.tip(cb, "무엇을 상대로 테스트할지. 연습은 '샘플 서버'. 바꾸면 설정 파일도 맞게 바뀐다")
        ttk.Label(f, text="서버 주소").grid(row=1, column=3, sticky="e", padx=(14, 4), pady=(4, 0))
        self.tip(ttk.Entry(f, textvariable=self.v_host, width=24), "서버가 있는 PC 주소. 이 PC면 127.0.0.1"
                 ).grid(row=1, column=4, sticky="w", pady=(4, 0))
        self.lbl_ready = tk.Label(f, text="● 확인 중", fg=COLORS["muted"], font=(self.fam, 13, "bold"))
        self.lbl_ready.grid(row=0, column=5, rowspan=2, padx=(18, 0))
        f.columnconfigure(1, weight=1)

    def _pick(self, var, types):
        p = filedialog.askopenfilename(initialdir=str(Path(var.get()).parent if var.get() else ROOT), filetypes=types)
        if p:
            var.set(p)
            self._save_settings()
            if var is self.v_xlsx:
                self._reload_excel_hints()
            else:
                self._fill_if_list()
                self._single_reload()

    def _mode_changed(self):
        mode = self.v_mode.get()
        if mode == MODES[2] and "sample-server" in self.v_cfg.get():
            self.v_cfg.set(str(ROOT / ("config.yaml" if (ROOT / "config.yaml").exists() else "config.example.yaml")))
        elif mode != MODES[2] and "sample-server" not in self.v_cfg.get():
            self.v_cfg.set(str(ROOT / "config.sample-server.yaml"))
        self._save_settings()
        self.log("GUI", f"대상 서버: {mode}, 설정 파일: {self.v_cfg.get()}")
        self._fill_if_list()
        self._single_reload()

    def _build_console(self, pw):
        f = ttk.LabelFrame(pw, text="실행 출력 (서버·테스트 도구의 메시지가 모두 여기에 나옵니다)", style="Card.TLabelframe")
        pw.add(f, weight=2)
        bar = ttk.Frame(f)
        bar.pack(fill=tk.X)
        ttk.Label(bar, text="빨강 = 오류·실패, 주황 = 주의, 초록 = 성공, 파랑 = 이 프로그램 안내", style="Hint.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="지우기", command=lambda: self.console.delete("1.0", tk.END)).pack(side=tk.RIGHT)
        self.v_follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="자동 스크롤", variable=self.v_follow).pack(side=tk.RIGHT, padx=6)
        self.console = ScrolledText(f, height=10, font=(self.mono, 10), bg="#fafafa")
        self.console.pack(fill=tk.BOTH, expand=True)
        for tag, color in (("err", COLORS["bad"]), ("ok", COLORS["good"]), ("gui", COLORS["primary"]), ("warn", COLORS["warn"])):
            self.console.tag_configure(tag, foreground=color)

    def log(self, src, line):
        self.out_q.put((src, line))

    def _line_tag(self, src, line):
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
                self.console.insert(tk.END, f"[{src}] {line}\n", self._line_tag(src, line))
                if self.v_follow.get():
                    self.console.see(tk.END)
                self._watch_summary(src, line)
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

    def select_tab(self, name):
        self.nb.select(self.tab_index[name])

    # ------------------------------------------------------------------ ① 서버
    def _tab_server(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="① 서버")
        self.banner(t, "① 서버 띄우기", "테스트할 상대 서버를 시작하고, 포트가 모두 '열림'(초록)이 되는지 봅니다. 모든 테스트의 출발점입니다.",
                    "tab_server")
        btn = ttk.Frame(t)
        btn.pack(fill=tk.X)
        self.tip(ttk.Button(btn, text="▶ 서버 시작", style="Good.TButton", command=self.start_servers),
                 "위에서 고른 '대상 서버'를 시작합니다. 로컬 jar는 가상 기관 → FEP 순서로 띄웁니다").pack(side=tk.LEFT)
        self.tip(ttk.Button(btn, text="■ 서버 중지", style="Danger.TButton", command=self.stop_servers),
                 "이 프로그램에서 띄운 서버(또는 도커 컨테이너)를 끕니다").pack(side=tk.LEFT, padx=8)
        self.tip(ttk.Button(btn, text="도커 로그 보기", command=self.docker_logs), "도커 컨테이너의 최근 로그 100줄").pack(side=tk.LEFT, padx=8)
        self.tip(ttk.Button(btn, text="jar 빌드 (mvn package)", command=self.build_jar),
                 "샘플 서버 소스를 빌드합니다. Maven 필요. 사내망에서 막히면 공유 폴더의 jar를 복사하세요").pack(side=tk.LEFT)

        g = ttk.LabelFrame(t, text="포트 상태 (3초마다 자동 확인)", style="Card.TLabelframe")
        g.pack(fill=tk.X, pady=12)
        self.st_labels = {}
        for i, (name, port, _, desc) in enumerate(ENDPOINTS):
            ttk.Label(g, text=name, width=14, font=(self.fam, 11, "bold")).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Label(g, text=f":{port}", width=6).grid(row=i, column=1, sticky="w")
            lb = tk.Label(g, text="확인 중", width=8, bg=COLORS["off"], fg="white", font=(self.fam, 11, "bold"))
            lb.grid(row=i, column=2, padx=6, pady=2)
            ttk.Label(g, text=desc, style="Hint.TLabel", width=34).grid(row=i, column=3, sticky="w")
            info = ttk.Label(g, text="", foreground=COLORS["ink"])
            info.grid(row=i, column=4, sticky="w")
            self.st_labels[port] = (lb, info)

        tips = ttk.LabelFrame(t, text="처음이라면 이 순서로", style="Card.TLabelframe")
        tips.pack(fill=tk.X)
        steps = ["① 서버 시작 → 포트 초록 확인", "④ 단건 전송으로 1건 보내 보기", "③ '2 기능' 실행 → 엑셀에 결과",
                 "③ '3 성능', '4 장애·복구'", "⑤ 보고서·로그 확인, 실패는 결함으로"]
        for i, s in enumerate(steps):
            tk.Label(tips, text=s, bg=COLORS["banner"], fg=COLORS["primary_d"], font=(self.fam, 11, "bold"), padx=8, pady=6,
                     wraplength=170).grid(row=0, column=i * 2, sticky="nsew")
            if i < len(steps) - 1:
                ttk.Label(tips, text="→", font=(self.fam, 13, "bold")).grid(row=0, column=i * 2 + 1, padx=4)

    def _status_loop(self):
        while True:
            host = self.host.strip() or "127.0.0.1"
            res = {}
            for _, port, is_admin, _ in ENDPOINTS:
                up = port_open(host, port)
                info = ""
                if up and is_admin:
                    try:
                        info = admin_send(host, port, "STATUS", 2)
                    except OSError as e:
                        info = str(e)
                res[port] = (up, info)
            self.ui(lambda r=res: self._show_status(r))
            time.sleep(3)

    def _show_status(self, res):
        for port, (up, info) in res.items():
            lb, il = self.st_labels[port]
            warn = bool(up and info and ("mode=NORMAL" not in info or "delay=0ms" not in info))
            lb.configure(text="열림" if up else "닫힘", bg=(COLORS["warn"] if warn else COLORS["good"]) if up else COLORS["off"])
            il.configure(text=info + ("   ← 장애 주입 중 (NORMAL로 되돌리기)" if warn else ""),
                         foreground=COLORS["warn"] if warn else COLORS["ink"])
        need = [9100, 9101, 9102] + ([9200, 9201] if self.v_mode.get() != MODES[2] else [])
        n_up = sum(res[p][0] for p in need)
        if n_up == len(need):
            self.lbl_ready.configure(text="● 서버 준비 완료", fg=COLORS["good"])
        elif n_up == 0:
            self.lbl_ready.configure(text="● 서버 꺼짐", fg=COLORS["muted"])
        else:
            self.lbl_ready.configure(text=f"● 일부만 열림 ({n_up}/{len(need)})", fg=COLORS["warn"])

    def start_servers(self):
        self._save_settings()
        mode = self.v_mode.get()
        if mode == MODES[0]:
            self.bg(self._start_local)
        elif mode == MODES[1]:
            self.run_cmd("docker", ["docker", "compose", "up", "-d", "--build"], SERVER_DIR)
        else:
            if "simulate" in self.servers and self.servers["simulate"].alive():
                self.log("GUI", "모의 서버가 이미 실행 중입니다")
                return
            self.servers["simulate"] = Proc("모의서버", [sys.executable, "-m", "metatest", "simulate", "-c", self.v_cfg.get()],
                                            ROOT, self.out_q)

    def _find_jar(self):
        if JAR.exists():
            return True
        alt = ROOT.parent / "sample-fep-server.jar"
        if alt.exists():
            JAR.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(alt, JAR)
            self.log("GUI", f"{alt} → {JAR} 복사")
            return True
        return False

    def _java(self):
        jh = os.environ.get("JAVA_HOME")
        if jh and (Path(jh) / "bin" / ("java.exe" if WIN else "java")).exists():
            return str(Path(jh) / "bin" / "java")
        return "java"

    def _start_local(self):
        if not self._find_jar():
            self.log("GUI", "jar가 없습니다. 'jar 빌드'를 누르거나 sample-fep-server.jar 를 sample-server/target/ 에 복사하세요")
            return
        host = "127.0.0.1"
        java = [self._java(), "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-jar", str(JAR)]
        for name, args, port in (("기관", ["--spring.profiles.active=institution"], 9200), ("FEP", [], 9100)):
            if port_open(host, port):
                self.log("GUI", f"{name}: 포트 {port}가 이미 열려 있어 건너뜀 (다른 서버가 실행 중인지 확인)")
                continue
            try:
                self.servers[name] = Proc(name, java + args, SERVER_DIR, self.out_q)
            except FileNotFoundError:
                self.log("GUI", "java 실행 파일을 찾지 못했습니다. Java 21을 설치하고 PATH 또는 JAVA_HOME을 설정하세요")
                return
            self.log("GUI", f"{name} 시작 중… (포트 {port} 대기)")
            for _ in range(60):
                if port_open(host, port):
                    self.log("GUI", f"{name} 기동 완료 (포트 {port})")
                    break
                if not self.servers[name].alive():
                    self.log("GUI", f"{name} 기동 실패: 위 출력 확인")
                    return
                time.sleep(0.5)

    def stop_servers(self):
        if self.v_mode.get() == MODES[1]:
            self.run_cmd("docker", ["docker", "compose", "down"], SERVER_DIR)
        for name, p in list(self.servers.items()):
            if p.alive():
                self.log("GUI", f"{name} 중지")
                self.bg(p.stop)
        self.servers = {k: v for k, v in self.servers.items() if v.alive()}

    def docker_logs(self):
        self.run_cmd("docker", ["docker", "compose", "logs", "--tail", "100"], SERVER_DIR)

    def build_jar(self):
        self.run_cmd("maven", ["mvn.cmd" if WIN else "mvn", "-B", "package", "-DskipTests"], SERVER_DIR)

    def run_cmd(self, name, args, cwd, on_exit=None):
        try:
            return Proc(name, args, cwd, self.out_q, on_exit)
        except FileNotFoundError:
            self.log("GUI", f"'{args[0]}' 명령을 찾을 수 없습니다 (설치·PATH 확인)")

    # ------------------------------------------------------------------ ② 장애 주입
    def _tab_fault(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="② 장애·결함 주입")
        self.banner(t, "② 장애 일부러 만들기", "버튼으로 회선 단절·무응답·지연 같은 장애를 만들고, 거래를 잃거나 두 번 처리하지 않는지 봅니다. "
                    "연습이 끝나면 NORMAL을 꼭 누르세요.", "tab_fault")
        body = ttk.Frame(t)
        body.pack(fill=tk.BOTH, expand=True)
        self.v_delay = tk.StringVar(value="3000")
        for col, (title, port, cmds) in enumerate((("FEP 쪽 (관리 포트 9101)", 9101, FEP_CMDS),
                                                   ("가상 대외기관 쪽 (관리 포트 9201)", 9201, INST_CMDS))):
            lf = ttk.LabelFrame(body, text=title, style="Card.TLabelframe")
            lf.grid(row=0, column=col, sticky="nsew", padx=6)
            for i, c in enumerate(cmds):
                style = "Good.TButton" if c == "NORMAL" else ("Danger.TButton" if c in ("BUGDUP", "RACEDUP") else "TButton")
                ttk.Button(lf, text=c, width=12, style=style, command=lambda c=c, p=port: self.admin(p, c)
                           ).grid(row=i, column=0, sticky="w", pady=2)
                ttk.Label(lf, text=CMD_HELP[c]).grid(row=i, column=1, sticky="w", padx=8)
            r = len(cmds)
            ttk.Button(lf, text="DELAY", width=12, command=lambda p=port: self.admin(p, f"DELAY {self.v_delay.get()}")
                       ).grid(row=r, column=0, sticky="w", pady=2)
            fr = ttk.Frame(lf)
            fr.grid(row=r, column=1, sticky="w", padx=8)
            ttk.Entry(fr, textvariable=self.v_delay, width=7).pack(side=tk.LEFT)
            ttk.Label(fr, text="ms 만큼 응답을 늦게 줌 = 상대가 느려짐").pack(side=tk.LEFT, padx=4)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        self.fault_result = tk.Label(t, text="", fg=COLORS["primary_d"], font=(self.fam, 12, "bold"), anchor="w")
        self.fault_result.pack(fill=tk.X, pady=8)
        ex = ttk.LabelFrame(t, text="연습 예시", style="Card.TLabelframe")
        ex.pack(fill=tk.X)
        ttk.Label(ex, justify=tk.LEFT, text=(
            "· FEP RACEDUP → ③ '동시 발사' → 응답은 정상인데 원장이 30건 (BURST_DOUBLE) → 응답만 보면 놓치는 결함\n"
            "· 기관 BLACKHOLE → ④ 단건 전송 → 5초 뒤 68, 원장 UNKNOWN → 기관 NORMAL → 약 15초 뒤 재조회 배치가 확정\n"
            "· FEP DROPREPLY → ④ 단건 전송(CONN_ERROR) → FEP NORMAL → '이 거래 재전송'으로 원거래 결과 확인\n"
            "· 파이썬 모의 서버는 FEP 관리(9101)만 있습니다.")).pack(anchor="w")

    def admin(self, port, command):
        host = self.v_host.get().strip() or "127.0.0.1"

        def work():
            try:
                r = admin_send(host, port, command)
                ok = r.startswith("OK")
            except OSError as e:
                r, ok = f"연결 실패: {e} (서버가 떠 있는지 ① 탭에서 확인)", False
            self.log("관리", f"{host}:{port} {command} → {r}")
            self.ui(lambda: self.fault_result.configure(text=f"{'✔' if ok else '✖'} {port} {command} → {r}",
                                                        fg=COLORS["primary_d"] if ok else COLORS["bad"]))
        self.bg(work)

    # ------------------------------------------------------------------ ③ 테스트 실행
    def _tab_test(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="③ 테스트 실행")
        self.banner(t, "③ 테스트 자동 실행", "테스트 엑셀의 케이스·시나리오를 자동으로 수행하고 결과를 같은 엑셀에 채웁니다. "
                    "실행 중에는 그 엑셀을 Excel에서 닫아 두세요.", "tab_test")
        steps = ttk.LabelFrame(t, text="엑셀 기반 단계 (번호 순서대로 하는 것이 기본)", style="Card.TLabelframe")
        steps.pack(fill=tk.X)
        defs = (("generate", "1 케이스 생성", "인터페이스목록을 보고 표준 테스트 케이스를 테스트케이스 시트에 추가", "TButton"),
                ("functional", "2 기능 테스트", "케이스를 한 건씩 보내 기대 응답코드와 비교. 실패는 결함관리대장에 자동 등록", "Primary.TButton"),
                ("performance", "3 성능 테스트", "거래량을 늘려 TPS·응답시간·오류율 측정 (성능테스트 시트)", "Primary.TButton"),
                ("failover", "4 장애·복구", "부하 중 장애를 넣고 복구 후 거래 유실·중복이 없는지 원장 대사 (장애복구테스트 시트)", "Primary.TButton"),
                ("all", "전체 (1~4)", "1부터 4까지 차례로", "TButton"))
        for i, (cmd, label, tiptext, style) in enumerate(defs):
            self.tip(ttk.Button(steps, text=label, width=14, style=style, command=lambda c=cmd: self.run_test(c)), tiptext
                     ).grid(row=0, column=i, padx=4)
        opt = ttk.Frame(steps)
        opt.grid(row=1, column=0, columnspan=5, sticky="w", pady=(10, 0))
        self.v_scale = tk.StringVar(value="0.005")
        self.v_only = tk.StringVar()
        self.v_pending = tk.BooleanVar()
        ttk.Label(opt, text="성능 시간 배율").pack(side=tk.LEFT)
        self.tip(ttk.Entry(opt, textvariable=self.v_scale, width=7),
                 "0.005 = 30분 시나리오를 9초로 줄여 '돌아가는지만' 확인. 실제 측정은 1").pack(side=tk.LEFT, padx=(4, 4))
        ttk.Label(opt, text="(1 = 시트 시간 그대로)", style="Hint.TLabel").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Label(opt, text="특정 ID만").pack(side=tk.LEFT)
        self.tip(ttk.Entry(opt, textvariable=self.v_only, width=26), "예) TC-FEP-001,TC-FEP-003 또는 PT-03. 비우면 전부"
                 ).pack(side=tk.LEFT, padx=4)
        self.tip(ttk.Checkbutton(opt, text="실패·미수행만", variable=self.v_pending),
                 "이미 성공한 케이스는 건너뜀. 결함 수정 후 재검증할 때 사용").pack(side=tk.LEFT, padx=10)

        row = ttk.Frame(t)
        row.pack(fill=tk.X, pady=10)
        b = ttk.LabelFrame(row, text="동일 거래 동시 발사 (이중 승인 찾기)", style="Card.TLabelframe")
        b.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.v_bif = tk.StringVar(value="IF-FEP-001")
        self.v_bn = tk.StringVar(value="30")
        self.v_bdata = tk.StringVar(value='{"amount": 10000}')
        for lbl, var, w in (("인터페이스", self.v_bif, 12), ("건수", self.v_bn, 4), ("요청 데이터", self.v_bdata, 22)):
            ttk.Label(b, text=lbl).pack(side=tk.LEFT)
            ttk.Entry(b, textvariable=var, width=w).pack(side=tk.LEFT, padx=(4, 10))
        self.tip(ttk.Button(b, text="발사", style="Primary.TButton", command=self.run_burst),
                 "같은 거래고유번호로 N건을 한순간에 보냄. 승인 1건만 되어야 정상(BURST_OK)").pack(side=tk.LEFT)
        e = ttk.LabelFrame(row, text="부하 스크립트 생성", style="Card.TLabelframe")
        e.pack(side=tk.LEFT, padx=(10, 0))
        self.v_outdir = tk.StringVar(value="loadtest")
        ttk.Entry(e, textvariable=self.v_outdir, width=12).pack(side=tk.LEFT, padx=4)
        self.tip(ttk.Button(e, text="JMeter/k6 생성", command=lambda: self.run_test("export-load")),
                 "성능팀 도구(JMeter .jmx, k6 .js)로 돌릴 스크립트를 만듦").pack(side=tk.LEFT)

        c = ttk.LabelFrame(t, text="실행 상태와 결과 요약", style="Card.TLabelframe")
        c.pack(fill=tk.X)
        ttk.Button(c, text="■ 실행 중지", style="Danger.TButton", command=self.stop_test).pack(side=tk.LEFT)
        self.test_state = tk.Label(c, text="대기 중", fg=COLORS["primary_d"], font=(self.fam, 12, "bold"))
        self.test_state.pack(side=tk.LEFT, padx=12)
        ttk.Button(c, text="결과 보고서 보기", command=lambda: (self.refresh_results(), self._show_latest_report())).pack(side=tk.RIGHT)
        self.test_summary = tk.Label(c, text="", font=(self.fam, 13, "bold"), justify=tk.LEFT, anchor="w", wraplength=700)
        self.test_summary.pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _watch_summary(self, src, line):
        if not self.test_proc or src != self.test_proc.name:
            return
        m = re.search(r"합계: \{'성공': (\d+), '실패': (\d+), '건너뜀': (\d+)\}", line)
        if m:
            ok, ng, sk = map(int, m.groups())
            self.test_summary.configure(text=f"기능: ✔ 성공 {ok}   ✖ 실패 {ng}   – 건너뜀 {sk}",
                                        fg=COLORS["good"] if ng == 0 else COLORS["bad"])
        elif "→ 구간" in line:
            bad = re.search(r"(불명|중복|유실) [1-9]", line)
            self.test_summary.configure(text="장애·복구: " + line.split("→", 1)[1].strip(), fg=COLORS["bad"] if bad else COLORS["good"])
        elif re.search(r"→ [\d.]+TPS", line):
            self.test_summary.configure(text="성능: " + line.split("→", 1)[1].strip(), fg=COLORS["ink"])
        elif "이중 처리" in line:
            self.test_summary.configure(text=line.strip(), fg=COLORS["bad"] if "의심" in line else COLORS["good"])

    def _base(self, cmd):
        return [sys.executable, "-m", "metatest", cmd, "-c", self.v_cfg.get()]

    def run_test(self, cmd):
        if self.test_proc and self.test_proc.alive():
            messagebox.showinfo("실행 중", "이미 실행 중인 테스트가 있습니다. 끝나거나 중지한 뒤 실행하세요.")
            return
        self._save_settings()
        if not Path(self.v_xlsx.get()).exists():
            messagebox.showerror("엑셀 없음", f"테스트 엑셀 파일이 없습니다:\n{self.v_xlsx.get()}")
            return
        args = self._base(cmd) + ["-x", self.v_xlsx.get()]
        if cmd in ("performance", "all") and self.v_scale.get().strip():
            args += ["--scale", self.v_scale.get().strip()]
        if self.v_only.get().strip() and cmd != "export-load":
            args += ["--only", self.v_only.get().strip()]
        if self.v_pending.get() and cmd in ("functional", "all"):
            args.append("--pending")
        if cmd == "export-load":
            args += ["--out-dir", self.v_outdir.get()]
        self._launch(cmd, args)

    def run_burst(self):
        if self.test_proc and self.test_proc.alive():
            messagebox.showinfo("실행 중", "이미 실행 중인 테스트가 있습니다.")
            return
        try:
            json.loads(self.v_bdata.get())
        except ValueError as e:
            messagebox.showerror("요청 데이터", f"JSON 형식 오류: {e}\n예) {{\"amount\": 10000}}")
            return
        self._launch("burst", self._base("burst") + ["--if", self.v_bif.get(), "-n", self.v_bn.get(), "--data", self.v_bdata.get()])

    def _launch(self, name, args):
        self.log("GUI", "실행: " + " ".join(f'"{a}"' if " " in a else a for a in args[1:]))
        self.test_state.configure(text=f"⏳ {name} 실행 중…", fg=COLORS["warn"])
        self.test_summary.configure(text="")
        t0 = time.time()

        def done(p, code):
            msg = f"{'✔' if code == 0 else '✖'} {name} 종료 ({time.time() - t0:.0f}초)"
            self.ui(lambda: (self.test_state.configure(text=msg, fg=COLORS["good"] if code == 0 else COLORS["bad"]),
                             self.refresh_results()))
        self.test_proc = Proc(name, args, ROOT, self.out_q, done)

    def stop_test(self):
        if self.test_proc and self.test_proc.alive():
            self.log("GUI", "테스트 중지 요청 (단계마다 저장되므로 끝난 단계 결과는 남는다)")
            self.bg(self.test_proc.stop)

    # ------------------------------------------------------------------ ④ 단건 전송 (레이아웃 기반 동적 입력)
    def _tab_single(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="④ 단건 전송")
        self.banner(t, "④ 전문 1건 보내 보기", "인터페이스를 고르면 그 인터페이스의 전문 항목으로 입력 칸이 바뀝니다. "
                    "값을 채워 보내고, 응답과 로그를 바로 확인하세요.", "tab_single")
        body = ttk.PanedWindow(t, orient=tk.HORIZONTAL)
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
        self.tip(ttk.Button(top, text="입력 칸 다시 만들기", command=self._single_reload),
                 "설정 파일·엑셀을 다시 읽어 이 인터페이스의 전문 항목으로 입력 칸을 만듭니다").pack(side=tk.LEFT)
        self.if_info = tk.Label(left, text="", fg=COLORS["primary_d"], anchor="w", justify=tk.LEFT, font=(self.fam, 10))
        self.if_info.pack(fill=tk.X, pady=(4, 6))

        self.form = ttk.LabelFrame(left, text="요청 항목 (이 인터페이스의 전문 레이아웃으로 만들어짐)", style="Card.TLabelframe")
        self.form.pack(fill=tk.X)
        extra = ttk.Frame(left)
        extra.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(extra, text="추가 항목(JSON)").pack(side=tk.LEFT)
        self.v_extra = tk.StringVar()
        self.tip(ttk.Entry(extra, textvariable=self.v_extra, width=40),
                 "레이아웃에 없는 항목을 더 보낼 때 (HTTP). 예) {\"channel\": \"APP\"}").pack(side=tk.LEFT, padx=4, fill=tk.X, expand=True)

        bf = ttk.Frame(left)
        bf.pack(fill=tk.X, pady=8)
        self.tip(ttk.Button(bf, text="보내기", style="Primary.TButton", command=self.send_single), "입력한 값으로 전문 1건 송신").pack(side=tk.LEFT)
        self.tip(ttk.Button(bf, text="전문 미리보기", command=self.preview_single),
                 "실제로 나갈 전문(고정길이는 길이헤더 포함)을 항목별로 보여 줍니다. 보내지는 않습니다").pack(side=tk.LEFT, padx=6)
        self.tip(ttk.Button(bf, text="이 거래 재전송", command=lambda: self.send_follow("0201")),
                 "방금 보낸 거래를 같은 거래고유번호, 거래구분 0201로 다시 보냄. 원거래 결과가 와야 정상").pack(side=tk.LEFT)
        self.tip(ttk.Button(bf, text="이 거래 취소", command=lambda: self.send_follow("0420")),
                 "방금 보낸 거래를 0420(취소)으로 보냄").pack(side=tk.LEFT, padx=6)
        bf2 = ttk.Frame(left)
        bf2.pack(fill=tk.X)
        ttk.Button(bf2, text="원장 조회", command=lambda: self.ledger_lookup(self.last_txn)).pack(side=tk.LEFT)
        ttk.Button(bf2, text="전문 로그 보기", command=lambda: self.log_search(self.last_txn)).pack(side=tk.LEFT, padx=6)
        self.lbl_last = ttk.Label(bf2, text="", style="Hint.TLabel")
        self.lbl_last.pack(side=tk.LEFT, padx=6)

        right = ttk.LabelFrame(body, text="결과", style="Card.TLabelframe")
        body.add(right, weight=2)
        self.single_verdict = tk.Label(right, text="", font=(self.fam, 16, "bold"), anchor="w")
        self.single_verdict.pack(fill=tk.X)
        self.single_out = ScrolledText(right, font=(self.mono, 10), width=50)
        self.single_out.pack(fill=tk.BOTH, expand=True)
        self.single_out.tag_configure("h", foreground=COLORS["primary_d"], font=(self.mono, 10, "bold"))
        self.after(200, lambda: (self._fill_if_list(), self._single_reload()))

    def _load_cfg(self):
        from metatest.config import load_config
        return load_config(self.v_cfg.get())

    def _reload_excel_hints(self):
        path = self.v_xlsx.get()

        def work():
            h = read_excel_hints(path) if Path(path).exists() else {"ids": [], "samples": {}}
            self.ui(lambda: self._apply_hints(h))
        self.bg(work)

    def _apply_hints(self, h):
        self.excel_hints = h
        self._fill_if_list()
        self._single_reload()

    def _fill_if_list(self):
        ids = []
        try:
            cfg = self._load_cfg()
            ids += [k for k in cfg.get("interfaces", {}) if k != "default" and not any(ch in k for ch in "*?[")]
        except Exception:
            pass
        ids += [i for i, _ in self.excel_hints["ids"]]
        vals = list(dict.fromkeys(ids or ["IF-FEP-001", "IF-EAI-001"]))
        self.cb_if.configure(values=vals)

    def _single_reload(self):
        from metatest.config import interface_conf
        for w in self.form.winfo_children():
            w.destroy()
        self.form_vars, self.form_meta = {}, []
        if_id = self.v_if.get().strip() or "default"
        try:
            cfg = self._load_cfg()
            conf = interface_conf(cfg, if_id)
        except Exception as e:
            self.cur = None
            self.if_info.configure(text=f"설정을 읽지 못했습니다: {e}", fg=COLORS["bad"])
            return
        pf = cfg.get("protocol_fields", {})
        proto = conf.get("protocol", "tcp").lower()
        lname = conf.get("request_layout")
        layout = cfg.get("layouts", {}).get(lname) or []
        self.cur = {"cfg": cfg, "conf": conf, "layout": layout, "proto": proto, "if_id": if_id}
        code_f = pf.get("code_field", "resp_code")
        req_fields = [f for f in layout if not f.get("response") and f["name"] != code_f]
        sample = self.excel_hints["samples"].get(if_id, {})
        name = dict(self.excel_hints["ids"]).get(if_id, "")
        where = conf.get("url") if proto == "http" else f"{conf.get('host')}:{conf.get('port')}"
        total = sum(int(f["length"]) for f in layout)
        txt = (f"{if_id} {name}  ·  {'HTTP JSON' if proto == 'http' else 'TCP 고정길이'} → {where}\n"
               f"전문 레이아웃: {lname or '(지정 없음)'}"
               + (f" · 요청 항목 {len(req_fields)}개 · 전문 길이 {total}바이트" if layout else "")
               + (" · 엑셀 '정상' 케이스 값으로 미리 채움" if sample else ""))
        self.if_info.configure(text=txt, fg=COLORS["primary_d"])
        row0 = 1
        if not req_fields:
            keys = [pf.get("msg_type_field", "msg_type"), pf.get("txn_id_field", "txn_id")] + (list(sample) or ["amount"])
            req_fields = [{"name": k, "length": 0, "type": "AN"} for k in dict.fromkeys(keys)]
            ttk.Label(self.form, text="이 인터페이스는 설정 파일에 전문 레이아웃(request_layout)이 없어 기본 항목으로 만들었습니다. "
                      "설정 파일에 레이아웃을 지정하면 정확한 항목이 나옵니다.", style="Hint.TLabel",
                      wraplength=600).grid(row=0, column=0, columnspan=4, sticky="w")
        for c, h in enumerate(("항목", "값", "형식", "설명")):
            ttk.Label(self.form, text=h, font=(self.fam, 10, "bold"), foreground=COLORS["muted"]
                      ).grid(row=row0, column=c, sticky="w", padx=4)
        enc = conf.get("encoding", "euc-kr")
        for i, f in enumerate(req_fields, start=row0 + 1):
            n = f["name"]
            ttk.Label(self.form, text=f.get("label", n) + (f"  ({n})" if f.get("label") else ""), font=(self.fam, 11, "bold")
                      ).grid(row=i, column=0, sticky="w", padx=4, pady=2)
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
            choices = f.get("values")
            if choices is None and n == pf.get("msg_type_field"):
                choices = [pf.get("default_msg_type", "0200"), pf.get("retransmit_msg_type", "0201"), pf.get("cancel_msg_type", "0420")]
            if choices:
                w = ttk.Combobox(self.form, textvariable=var, values=[str(c) for c in choices], width=27)
            else:
                w = ttk.Entry(self.form, textvariable=var, width=30)
            w.grid(row=i, column=1, sticky="w", padx=4)
            if n == pf.get("txn_id_field"):
                self.tip(w, "{AUTO} = 보낼 때마다 새 거래고유번호를 만듦. 특정 번호로 보내려면 직접 입력")
            fmt = (f"{'숫자' if f.get('type', 'AN').upper() == 'N' else '문자'} {f['length']}바이트") if f.get("length") else ""
            lb_fmt = tk.Label(self.form, text=fmt, fg=COLORS["muted"], font=(self.fam, 10))
            lb_fmt.grid(row=i, column=2, sticky="w", padx=4)
            ttk.Label(self.form, text=f.get("desc", ""), style="Hint.TLabel").grid(row=i, column=3, sticky="w", padx=4)
            self.form_vars[n] = var
            self.form_meta.append((f, var, lb_fmt))
            var.trace_add("write", lambda *_, ff=f, vv=var, lb=lb_fmt, base=fmt: self._validate(ff, vv, lb, base, enc))
            self._validate(f, var, lb_fmt, fmt, enc)
        self.s["single_if"] = if_id

    def _validate(self, f, var, lb, base, enc):
        v = var.get()
        if not f.get("length") or v == "{AUTO}":
            lb.configure(text=base, fg=COLORS["muted"])
            return True
        problems = []
        try:
            blen = len(v.encode(enc))
        except UnicodeEncodeError:
            blen, problems = len(v), [f"{enc}로 못 바꾸는 글자"]
        if blen > int(f["length"]):
            problems.append(f"{blen}바이트로 {f['length']} 초과")
        if f.get("type", "AN").upper() == "N" and v and not v.lstrip("-").isdigit():
            problems.append("숫자만")
        if problems:
            lb.configure(text="⚠ " + ", ".join(problems), fg=COLORS["bad"])
            return False
        lb.configure(text=f"{base} (현재 {blen})" if v else base, fg=COLORS["muted"])
        return True

    def _collect(self):
        data = {k: v.get().strip() for k, v in self.form_vars.items()}
        if self.cur["proto"] == "http":
            data = {k: v for k, v in data.items() if v != ""}
        if self.v_extra.get().strip():
            try:
                extra = json.loads(self.v_extra.get())
                if not isinstance(extra, dict):
                    raise ValueError("JSON 객체 {…} 여야 합니다")
                data.update({k: str(v) for k, v in extra.items()})
            except ValueError as e:
                messagebox.showerror("추가 항목", f"JSON 형식 오류: {e}")
                return None
        bad = [f.get("label", f["name"]) for f, var, lb in self.form_meta if str(lb.cget("fg")) == COLORS["bad"]]
        if bad and not messagebox.askyesno("입력 확인", f"형식이 맞지 않는 항목이 있습니다: {', '.join(bad)}\n"
                                                      "그대로 보내면 전문을 만들지 못할 수 있습니다(BUILD_ERROR). 보낼까요?"):
            return None
        return data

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
        out = [("=== 전문 미리보기 (아직 보내지 않음)\n", "h")]
        if self.cur["proto"] == "http":
            out.append(("HTTP POST " + conf.get("url", "") + "\n" + json.dumps(fields, ensure_ascii=False, indent=1) + "\n\n", None))
        else:
            enc = conf.get("encoding", "euc-kr")
            hl = int(conf.get("length_header", 4))
            try:
                body = L.build(layout, fields, enc)
            except L.LayoutError as e:
                self._single_show(out + [(f"전문을 만들 수 없음: {e}\n\n", None)])
                return
            raw = frame(body, hl)
            out.append((f"길이헤더 '{raw[:hl].decode()}' + 본문 {len(body)}바이트\n", None))
            pos = 0
            for f in layout:
                ln = int(f["length"])
                seg = body[pos:pos + ln].decode(enc, "replace")
                out.append((f"{pos:>3}~{pos + ln - 1:<3} {f.get('label', f['name'])} [{seg}]\n", None))
                pos += ln
            out.append(("전체: " + raw.decode(enc, "replace") + "\n\n", None))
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
        data = self._collect()
        if data is None:
            return
        cfg, conf, if_id, layout = self.cur["cfg"], dict(self.cur["conf"]), self.cur["if_id"], self.cur["layout"]
        host = self.v_host.get().strip()
        if host and conf.get("host") in ("127.0.0.1", "localhost"):
            conf["host"] = host
        if host and "url" in conf:
            conf["url"] = re.sub(r"//(127\.0\.0\.1|localhost)", "//" + host, conf["url"])
        pf = cfg.get("protocol_fields", {})
        code_f = pf.get("code_field", "resp_code")
        self.single_verdict.configure(text="⏳ 보내는 중…", fg=COLORS["muted"])

        def work():
            try:
                fields = fill_fields(cfg, if_id, data)
                client = make_client(conf, cfg["layouts"])

                async def go():
                    try:
                        return await client.send(fields)
                    finally:
                        await client.close()
                res = asyncio.run(go())
            except Exception as e:
                self.ui(lambda: (self._single_show([(f"오류: {e}\n\n", None)]),
                                 self.single_verdict.configure(text="✖ 보내지 못함", fg=COLORS["bad"])))
                return
            tid = fields.get(pf.get("txn_id_field", "txn_id"))
            self.last_txn = tid
            code = res.code(code_f)
            labels = {f["name"]: f.get("label", f["name"]) for f in layout}
            lines = [(f"=== {time.strftime('%H:%M:%S')} {if_id}  거래 {tid}\n", "h"),
                     (f"보냄: {json.dumps(fields, ensure_ascii=False)}\n", None),
                     (f"결과: {res.status}  {res.elapsed_ms:.0f}ms  {res.detail}\n", None)]
            lines += [(f"  {labels.get(k, k)} = {v}\n", None) for k, v in res.fields.items()]
            lines.append(("\n", None))
            if code in pf.get("success_codes", ["00"]):
                verdict, color = f"✔ 응답코드 {code} (정상 승인)", COLORS["good"]
            elif res.status == "OK":
                verdict, color = f"■ 응답코드 {code} {res.fields.get('resp_msg', '')}".strip(), COLORS["warn"]
            else:
                verdict, color = f"✖ {code} – 응답 없음/연결 오류", COLORS["bad"]
            self.log("단건", f"{if_id} txn={tid} → {res.status} {res.fields.get(code_f, '')} {res.elapsed_ms:.0f}ms")
            self.ui(lambda: (self._single_show(lines), self.single_verdict.configure(text=verdict, fg=color),
                             self.lbl_last.configure(text=f"마지막 거래: {tid}"), self.v_txn.set(tid)))
        self.bg(work)

    def _single_show(self, parts):
        for text, tag in parts:
            self.single_out.insert(tk.END, text, tag)
        self.single_out.see(tk.END)

    # ------------------------------------------------------------------ ⑤ 결과·로그·원장
    def _tab_results(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="⑤ 결과·로그·원장")
        self.banner(t, "⑤ 결과 확인과 원인 찾기", "실행 보고서를 읽고, 실패한 거래는 거래고유번호로 전문 로그와 원장을 찾아 원인을 봅니다.", "tab_result")
        top = ttk.Frame(t)
        top.pack(fill=tk.X)
        ttk.Button(top, text="엑셀 열기", command=lambda: self.open_path(self.v_xlsx.get())).pack(side=tk.LEFT)
        ttk.Button(top, text="결과 폴더", command=lambda: self.open_path(ROOT / "results")).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="로그 폴더", command=lambda: self.open_path(SERVER_DIR / "logs")).pack(side=tk.LEFT)
        ttk.Separator(top, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        ttk.Label(top, text="거래고유번호").pack(side=tk.LEFT)
        ttk.Entry(top, textvariable=self.v_txn, width=24).pack(side=tk.LEFT, padx=4)
        self.tip(ttk.Button(top, text="전문 로그 검색", style="Primary.TButton", command=lambda: self.log_search(self.v_txn.get())),
                 "서버 로그에서 이 거래의 모든 줄을 모아 봅니다").pack(side=tk.LEFT)
        self.tip(ttk.Button(top, text="원장 조회", command=lambda: self.ledger_lookup(self.v_txn.get())),
                 "이 거래가 원장(거래 기록)에 어떤 상태로 있는지 (샘플 서버만)").pack(side=tk.LEFT, padx=4)
        self.tip(ttk.Button(top, text="원장 현황", command=self.ledger_stats), "상태별 건수. UNKNOWN·PENDING이 남아 있으면 확인 필요").pack(side=tk.LEFT)
        self.tip(ttk.Button(top, text="기관 대사", command=self.recon), "FEP 원장과 가상 기관 원장을 거래번호로 하나씩 비교").pack(side=tk.LEFT, padx=4)

        pw = ttk.PanedWindow(t, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, pady=8)
        lf = ttk.Frame(pw)
        pw.add(lf, weight=1)
        ttk.Label(lf, text="실행 보고서 (최신이 위)", font=(self.fam, 11, "bold")).pack(anchor="w")
        self.res_list = tk.Listbox(lf, width=22, font=(self.fam, 11))
        self.res_list.pack(fill=tk.BOTH, expand=True)
        self.res_list.bind("<<ListboxSelect>>", lambda e: self._show_report())
        ttk.Button(lf, text="새로고침", command=self.refresh_results).pack(fill=tk.X)
        self.res_view = ScrolledText(pw, font=(self.mono, 10))
        pw.add(self.res_view, weight=4)
        for tag, color in (("ok", COLORS["good"]), ("err", COLORS["bad"]), ("warn", COLORS["warn"]), ("h", COLORS["primary_d"])):
            self.res_view.tag_configure(tag, foreground=color)
        self.res_view.tag_configure("h", font=(self.mono, 11, "bold"))
        self.refresh_results()

    def view(self, title, text):
        self.select_tab("results")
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
            elif ln.startswith("#") or ln.startswith("---"):
                tag = "h"
            self.res_view.insert(tk.END, ln + "\n", tag)

    def refresh_results(self):
        self.reports = sorted(glob.glob(str(ROOT / "results" / "run_*.md")), reverse=True)
        self.res_list.delete(0, tk.END)
        for p in self.reports:
            s = Path(p).stem.replace("run_", "")
            self.res_list.insert(tk.END, f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[9:11]}:{s[11:13]}:{s[13:15]}" if len(s) >= 15 else s)

    def _show_latest_report(self):
        if self.reports:
            self.res_list.selection_clear(0, tk.END)
            self.res_list.selection_set(0)
            self._show_report()
        else:
            self.select_tab("results")

    def _show_report(self):
        sel = self.res_list.curselection()
        if sel:
            p = Path(self.reports[sel[0]])
            self.view(p.name, p.read_text(encoding="utf-8"))

    def open_path(self, p):
        p = Path(p)
        if not p.exists():
            messagebox.showinfo("없음", f"아직 없습니다: {p}")
            return
        if WIN:
            os.startfile(str(p))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])

    def log_search(self, txn):
        txn = (txn or "").strip()
        if not txn:
            messagebox.showinfo("거래번호", "거래고유번호를 입력하세요 (단건 전송 뒤에는 자동으로 채워짐)")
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
            out.append(f"로그 파일이 없습니다: {SERVER_DIR / 'logs'} (샘플 서버를 이 폴더에서 띄웠는지 확인. 파이썬 모의 서버는 로그 파일 없음)")
        elif not out:
            out.append("일치하는 줄이 없습니다. 로그는 1~2초 늦게 기록되니 잠시 뒤 다시 검색해 보세요.")
        out.append("읽는 순서: IN(도구→FEP) → INST-REQ(FEP→기관) → INST-RES(기관→FEP) → OUT(FEP→도구). app.log에서 처리 판단 확인")
        self.view(f"전문 로그 {txn}", "\n".join(out))

    def _http_get(self, path, title):
        host = self.v_host.get().strip() or "127.0.0.1"

        def work():
            try:
                with urllib.request.urlopen(f"http://{host}:9102{path}", timeout=5) as r:
                    body = json.dumps(json.loads(r.read().decode()), ensure_ascii=False, indent=1)
            except Exception as e:
                body = f"조회 실패: {e}\n(원장 조회는 샘플 서버만 지원. 서버가 떠 있는지 확인)"
            self.ui(lambda: self.view(title, body))
        self.bg(work)

    def ledger_lookup(self, txn):
        txn = (txn or "").strip()
        if not txn:
            messagebox.showinfo("거래번호", "거래고유번호를 입력하세요")
            return
        self.v_txn.set(txn)
        self._http_get(f"/ledger/{urllib.request.quote(txn)}", f"원장 {txn}  (status: APPROVED 승인 / REJECTED 거절 / "
                                                                f"CANCELLED 취소 / UNKNOWN 결과 모름 / PENDING 처리 중)")

    def ledger_stats(self):
        self._http_get("/ledger", "원장 상태별 건수")

    def recon(self):
        script = SERVER_DIR / "tools" / "recon.py"
        if self.v_mode.get() == MODES[1]:
            tmp = Path(tempfile.mkdtemp(prefix="recon_"))

            def after_cp(p, code):
                if code == 0:
                    self.run_cmd("대사", [sys.executable, str(script), str(tmp)], ROOT)
            self.log("GUI", f"도커 볼륨의 원장 파일을 {tmp} 로 복사해 대사합니다")
            self.run_cmd("docker", ["docker", "compose", "cp", "fep:/app/data/.", str(tmp)], SERVER_DIR, after_cp)
        elif self.v_mode.get() == MODES[0]:
            self.run_cmd("대사", [sys.executable, str(script), str(SERVER_DIR / "data")], ROOT)
        else:
            self.log("GUI", "기관 대사는 샘플 서버에서만 됩니다 (파이썬 모의 서버는 기관 원장이 따로 없음)")

    # ------------------------------------------------------------------ ? 도움말
    def _tab_help(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="? 도움말")
        top = ttk.Frame(t)
        top.pack(fill=tk.X)
        ttk.Label(top, text="도움말 검색", font=(self.fam, 12, "bold")).pack(side=tk.LEFT)
        self.v_hsearch = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.v_hsearch, width=40, font=(self.fam, 12))
        e.pack(side=tk.LEFT, padx=6)
        e.bind("<Return>", lambda ev: self._help_search())
        ttk.Button(top, text="찾기", style="Primary.TButton", command=self._help_search).pack(side=tk.LEFT)
        ttk.Button(top, text="챗봇에게 물어보기", command=lambda: (self.select_tab("chat"), self.v_chat.set(self.v_hsearch.get()))
                   ).pack(side=tk.LEFT, padx=6)
        pw = ttk.PanedWindow(t, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, pady=8)
        self.help_list = tk.Listbox(pw, width=28, font=(self.fam, 12), activestyle="none", selectbackground=COLORS["primary"])
        pw.add(self.help_list, weight=1)
        for _, title, _, _ in helpdocs.TOPICS:
            self.help_list.insert(tk.END, "  " + title)
        self.help_list.bind("<<ListboxSelect>>", lambda e: self._help_show_sel())
        self.help_view = ScrolledText(pw, font=(self.fam, 12), wrap=tk.WORD, padx=12, pady=10)
        pw.add(self.help_view, weight=4)
        self.help_view.tag_configure("title", font=(self.fam, 16, "bold"), foreground=COLORS["primary_d"])
        self.help_view.tag_configure("mark", background="#fff59d")
        self.help_list.selection_set(0)
        self._help_show(0)

    def _help_show_sel(self):
        sel = self.help_list.curselection()
        if sel:
            self._help_show(sel[0])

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
                end = f"{pos}+{len(w)}c"
                v.tag_add("mark", pos, end)
                start = end
        v.configure(state=tk.DISABLED)

    def _help_search(self):
        hits, words = search_help(self.v_hsearch.get(), n=1)
        if not hits:
            messagebox.showinfo("도움말", "맞는 항목을 찾지 못했습니다. 다른 낱말로 찾거나 챗봇에게 물어보세요.")
            return
        idx = [t[0] for t in helpdocs.TOPICS].index(hits[0][1])
        self.help_list.selection_clear(0, tk.END)
        self.help_list.selection_set(idx)
        self.help_list.see(idx)
        self._help_show(idx, words)

    def show_help(self, topic_id):
        idx = [t[0] for t in helpdocs.TOPICS].index(topic_id)
        self.select_tab("help")
        self.help_list.selection_clear(0, tk.END)
        self.help_list.selection_set(idx)
        self.help_list.see(idx)
        self._help_show(idx)

    # ------------------------------------------------------------------ 챗봇
    def _tab_chat(self):
        t = ttk.Frame(self.nb, padding=12)
        self.nb.add(t, text="💬 챗봇")
        ok, _ = ai_available()
        self.banner(t, "도움말 챗봇", "용어, 테스트 방법, 결과 읽는 법, 오류 해결을 물어보세요. 기본은 이 PC 안의 도움말에서 찾아 답하고, "
                    "Claude 연결이 되어 있으면 AI가 풀어서 답합니다.", "start")
        opt = ttk.Frame(t)
        opt.pack(fill=tk.X)
        self.v_ai = tk.BooleanVar(value=ok)
        self.tip(ttk.Checkbutton(opt, text="Claude AI로 답하기", variable=self.v_ai, command=self._chat_mode_label),
                 "pip install anthropic 후 'ant auth login' 또는 환경변수 ANTHROPIC_API_KEY 설정이 필요합니다. "
                 "연결이 안 되면 자동으로 도움말 검색 답변으로 바뀝니다").pack(side=tk.LEFT)
        ttk.Label(opt, text="모델").pack(side=tk.LEFT, padx=(14, 4))
        ttk.Entry(opt, textvariable=self.v_model, width=18).pack(side=tk.LEFT)
        self.v_ctx = tk.BooleanVar(value=False)
        self.tip(ttk.Checkbutton(opt, text="최근 실행 출력 함께 보내기", variable=self.v_ctx),
                 "아래 '실행 출력'의 마지막 40줄을 질문에 붙여 보냅니다 (오류 원인을 물을 때). AI 모드에서만 외부로 전송됩니다"
                 ).pack(side=tk.LEFT, padx=14)
        self.lbl_chatmode = tk.Label(opt, text="", font=(self.fam, 10, "bold"))
        self.lbl_chatmode.pack(side=tk.RIGHT)
        self._chat_mode_label()

        self.chat_view = ScrolledText(t, font=(self.fam, 12), wrap=tk.WORD, padx=10, pady=8, height=14)
        self.chat_view.pack(fill=tk.BOTH, expand=True, pady=8)
        self.chat_view.tag_configure("me", foreground="white", background=COLORS["primary"], lmargin1=260, lmargin2=260,
                                     rmargin=8, spacing1=4, spacing3=4, font=(self.fam, 12, "bold"))
        self.chat_view.tag_configure("bot", foreground=COLORS["ink"], background="#eceff1", lmargin1=8, lmargin2=8,
                                     rmargin=160, spacing1=4, spacing3=4)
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
            lines = self.console.get("1.0", tk.END).strip().splitlines()[-40:]
            ctx = "\n\n[최근 실행 출력]\n" + "\n".join(lines)
        state = (f"[현재 화면 상태] 대상 서버: {self.v_mode.get()}, 설정 파일: {Path(self.v_cfg.get()).name}, "
                 f"서버 상태: {self.lbl_ready.cget('text')}")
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
                       system=[{"type": "text", "text": chatbot_system(), "cache_control": {"type": "ephemeral"}}],
                       messages=history)
            try:
                resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **req)
            except TypeError:      # 오래된 SDK: fallbacks 인자를 모름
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

    # ------------------------------------------------------------------ 종료
    def _on_close(self):
        running = [n for n, p in self.servers.items() if p.alive()]
        if running:
            ans = messagebox.askyesnocancel("종료", f"이 프로그램에서 띄운 서버({', '.join(running)})를 중지할까요?\n"
                                                    "아니요 = 서버는 계속 실행")
            if ans is None:
                return
            if ans:
                for n in running:
                    self.servers[n].stop()
        if self.test_proc and self.test_proc.alive():
            self.test_proc.stop()
        self._save_settings()
        self.destroy()


def main():
    os.chdir(ROOT)
    App().mainloop()


if __name__ == "__main__":
    main()
