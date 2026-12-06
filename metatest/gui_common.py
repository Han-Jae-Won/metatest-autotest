"""GUI 공용 부품: 상태 저장소, 프로세스 실행, 툴팁, 표 편집, 도움말 검색·챗봇."""
import os
import re
import socket
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import helpdocs

WIN = os.name == "nt"
COLORS = {"primary": "#1565c0", "primary_d": "#0d47a1", "good": "#2e7d32", "good_d": "#1b5e20", "bad": "#c62828",
          "bad_d": "#8e0000", "warn": "#ef6c00", "muted": "#757575", "banner": "#e3f2fd", "ink": "#263238",
          "tip": "#fffde7", "off": "#9e9e9e", "side": "#263238", "side_sel": "#1565c0", "bar": "#eceff1",
          "row_ok": "#e8f5e9", "row_bad": "#ffebee", "row_warn": "#fff3e0"}

# 표 이름을 쉬운 말로
FRIENDLY = {"인터페이스목록": "인터페이스 목록", "테스트케이스": "테스트 케이스", "결함관리대장": "결함(문제) 관리",
            "성능테스트": "성능 시나리오", "장애복구테스트": "장애·복구 시나리오"}
SHEET_HELP = {
    "인터페이스목록": "테스트할 연계(거래 종류) 목록입니다. 여기 있는 인터페이스마다 테스트 케이스를 만듭니다.",
    "테스트케이스": "한 줄 = 확인할 상황 하나. '요청 데이터'와 '기대 응답코드'를 채우면 자동으로 테스트됩니다.",
    "결함관리대장": "테스트에서 나온 문제 목록. 자동 테스트가 실패하면 여기에 자동으로 등록됩니다.",
    "성능테스트": "얼마나 많은 거래를 얼마나 빨리 처리하는지 재는 시나리오. 위쪽 기준값으로 적합/부적합을 판정합니다.",
    "장애복구테스트": "고장(회선 끊김 등)이 나도 거래를 잃거나 두 번 처리하지 않는지 보는 시나리오.",
}
# 열 설명 (편집 창에 표시)
COL_HELP = {
    "인터페이스 ID": "연계를 구별하는 번호. 예) IF-FEP-001", "구분": "FEP(대외 기관 연계) 또는 EAI(사내 시스템 연계)",
    "연계 방식": "동기(바로 응답) / 비동기(나중에 응답) / 배치(파일 일괄)", "메타 등록": "메타시스템에 등록됐는지",
    "요청 형식": "보내는 전문 모양: JSON(기본) / XML / 전문(고정길이). 비우면 설정 파일을 따름 (TCP=전문, HTTP=JSON)",
    "응답 형식": "받는 응답 모양: JSON(기본) / XML / 전문(고정길이). 요청과 달라도 됨",
    "요청 구조": "단건(항목 한 벌) / 다건(같은 항목이 여러 행 반복) / 단건+다건(한 번 나오는 항목 + 반복 행). 반복할 항목은 '반복 항목' 칸 또는 레이아웃의 type: LIST",
    "응답 구조": "단건 / 다건(예: 내역 여러 건) / 단건+다건(예: 합계 + 내역 반복)",
    "반복 항목": "다건·단건+다건일 때 반복할 항목 이름 (쉼표로). 예) amount, card_no 최대 50  · 비우면 다건 = 공통 항목 뺀 전부. 레이아웃에 type: LIST가 있으면 그것을 씀",
    "엔드포인트": "HTTP 연계의 주소 경로. 예) /api/members  (서버 주소·포트는 대상 서버 것을 씀) 또는 전체 주소 http://host:8080/api/x. {IF_ID} = 인터페이스 ID. 비우면 설정 파일 url. TCP(전문) 연계는 안 씀",
    "HTTP 메서드": "POST(기본, 본문으로 보냄) / GET·DELETE(항목을 주소 뒤 ?a=1&b=2 로 보냄) / PUT / PATCH",
    "대상 서버": "이 인터페이스만 보낼 서버 (🖥 서버 화면에 등록한 이름). 비우면 위에서 고른 기본 서버로 보냄",
    "확인 상태": "가정 / 확인 / 제외 (제외는 부하 스크립트에서 빠짐)",
    "TC ID": "테스트 케이스 번호. 예) TC-FEP-001", "시나리오 유형": "정상 / 오류 / 예외 / 경계값",
    "요청 데이터": 'JSON 형식. 예) {"amount": 10000}  · test_flag로 상대 반응 지정(TO 무응답, E1 오류)  · _mode로 특수 동작(cancel, duplicate, retransmit)',
    "기대 응답코드": "정상이면 00. 여러 개면 00|94. 응답이 없어야 하면 TIMEOUT",
    "수행 결과": "자동 테스트가 채움: 성공 / 실패 / 미수행", "실제 결과": "자동 테스트가 채움: 실제 응답코드와 걸린 시간",
    "결함 ID": "실패하면 자동 등록된 결함 번호", "상태": "등록 → 조치중 → 수정완료 → (재테스트 통과 시) 종료 / 재오픈",
    "등급": "치명 / 높음 / 보통 / 낮음", "원인 구분": "메타 등록 오류 / 프로그램 / 기관 / 환경 / 테스트 데이터",
    "보낼 대상": "무엇을 보낼지. '인터페이스 1개만' = 한 거래만 집중해서, '여러 인터페이스 섞기' = 실제 운영처럼 여러 거래를 비율대로 섞어서. "
             "비우면 설정 파일(config)의 기본 거래 구성으로 보냄",
    "보낼 인터페이스 (비율)": "보낼 인터페이스 ID와 비율. 예) 1개만: IF-FEP-001 / 섞기: IF-FEP-001 60, IF-EAI-001 30, IF-EAI-003 10 "
                       "(=10건 중 6건·3건·1건). 비율 합이 100이 아니어도 됨. 🧭 쉬운 설정 화면에서 고르면 자동으로 채워짐",
    "부하 방식": "부하를 거는 방법 2가지 중 고르기. "
             "① 초당 건수(TPS): '1초에 몇 건' 보낼지 정함 (예: 목표 200TPS × 부하 수준 1 = 1초에 200건). "
             "② 동시 사용자(JMeter 방식): '몇 명이 동시에' 보내는지 정함 (예: 100명이 10초 동안 차례로 들어와 1명당 10번씩)",
    "부하 수준 (목표 대비)": "[초당 건수 방식] 목표 TPS의 몇 배로 보낼지. 예) 목표 200TPS에 0.5 → 1초에 100건, 1 → 200건",
    "부하 TPS": "[초당 건수 방식] 자동 계산 = 목표 TPS × 부하 수준 (초당 보낼 건수). 동시 사용자 방식이면 비어 있음",
    "동시 사용자 수": "[동시 사용자 방식] 동시에 거래를 보내는 가상 사용자 수 (JMeter의 쓰레드 수). "
                "예) 100 → 100명이 각자 '보내고 → 응답 받고 → 또 보내기'를 반복",
    "다 채우는 시간 (초)": "[동시 사용자 방식] 사용자 수를 다 채울 때까지 걸리는 시간 (JMeter의 Ramp-up). "
                    "예) 100명, 10초 → 1초에 10명씩 늘어남. 0이면 한꺼번에 시작",
    "1명당 보낼 횟수": "[동시 사용자 방식] 사용자 1명이 거래를 몇 번 보낼지 (JMeter의 루프). "
                 "예) 100명, 10초, 10회 → 1초에 10명씩 늘어 총 1000건. 0이면 '지속 시간' 동안 계속 보냄",
    "생각 시간 (ms)": "[동시 사용자 방식, 선택] 한 사용자가 응답을 받고 다음 거래를 보내기 전 쉬는 시간. 예) 1000 = 1초 쉬고 보냄. 비우면 0",
    "실행 구분": "자동 기록: 설계대로 다 돌렸으면 '정식 실행', 시간을 줄여 빨리 확인했으면 '⚡ 짧은 실행' (이때 판정은 참고용)",
    "지속 시간·방법": "얼마나 오래 보낼지. 예) 30분, 1시간, 단계 증가(10분마다 +10%). 동시 사용자 방식에서는 '1명당 보낼 횟수'가 0일 때만 씀", "판정": "자동 계산 (기준값과 비교)",
    "대사 결과": "자동 테스트가 채움: 일치 / 불일치 (보낸 거래와 원장을 하나씩 비교)",
    "장애 시점 거래 수": "장애가 난 동안 보낸 거래 수", "상태 불명 건수": "결과를 끝내 알 수 없는 거래 (0이어야 함)",
    "중복 처리 건수": "두 번 처리된 거래 (0이어야 함)", "유실 건수": "없어진 거래 (0이어야 함)",
}
CHOICES = {
    "구분": ["FEP", "EAI"], "연계 방식": ["동기", "비동기", "배치"], "요청 형식": ["JSON", "XML", "전문"], "응답 형식": ["JSON", "XML", "전문"],
    "HTTP 메서드": ["POST", "GET", "PUT", "PATCH", "DELETE"], "요청 구조": ["단건", "다건", "단건+다건"], "응답 구조": ["단건", "다건", "단건+다건"], "메타 등록": ["등록", "미등록"], "확인 상태": ["가정", "확인", "제외"],
    "시나리오 유형": ["정상", "오류", "예외", "경계값"], "수행 결과": ["미수행", "성공", "실패"], "테스트 단계": ["연계", "통합"],
    "상태": ["등록", "조치중", "수정완료", "재검증중", "재오픈", "종료", "취소"], "등급": ["치명", "높음", "보통", "낮음"],
    "원인 구분": ["메타 등록 오류", "프로그램", "기관", "환경", "테스트 데이터"], "재검증 결과": ["통과", "실패"], "대사 결과": ["일치", "불일치"],
    "부하 방식": ["초당 건수(TPS)", "동시 사용자(JMeter 방식)"], "보낼 대상": ["", "인터페이스 1개만", "여러 인터페이스 섞기"],
    "종류": ["샘플 서버 (로컬 jar)", "샘플 서버 (도커)", "파이썬 모의 서버", "외부 서버 (직접 기동)"],
}
LONG_COLS = {"테스트 내용", "기대 결과", "실제 결과", "요청 데이터", "결함 내용", "재현 절차·로그", "원인·조치 내용", "관찰 내용·병목",
             "관찰 내용", "확인 내용", "장애 유발 방법", "장애 중 기대 동작", "복구 후 기대 결과", "메모"}


def child_env():
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def port_open(host, port, timeout=0.5):
    try:
        with socket.create_connection((host, int(port)), timeout):
            return True
    except (OSError, ValueError, TypeError):
        return False


def admin_send(host, port, command, timeout=5):
    with socket.create_connection((host, int(port)), timeout) as s:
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


class State:
    """전역 상태. 어느 화면에서든 같은 값을 보고, 값이 바뀌면 구독한 화면이 다시 그린다.
    set()은 메인 스레드에서만 부른다 (작업 스레드는 App.ui()로 넘김)."""

    def __init__(self, **init):
        self._v = dict(init)
        self._subs = {}

    def get(self, k, default=None):
        return self._v.get(k, default)

    def set(self, k, v):
        if self._v.get(k) == v and not isinstance(v, (dict, list)):
            return
        self._v[k] = v
        for fn in list(self._subs.get(k, [])) + list(self._subs.get("*", [])):
            try:
                fn(k, v)
            except tk.TclError:
                pass

    def on(self, keys, fn):
        for k in (keys if isinstance(keys, (list, tuple)) else [keys]):
            self._subs.setdefault(k, []).append(fn)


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
        tk.Label(self.win, text=self.text() if callable(self.text) else self.text, justify=tk.LEFT, bg=COLORS["tip"],
                 relief=tk.SOLID, bd=1, wraplength=420, padx=8, pady=6).pack()

    def _hide(self, _=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.win:
            self.win.destroy()
            self.win = None


def tip(w, text):
    Tip(w, text)
    return w


# ---------------------------------------------------------------------- 표 편집
class RowDialog(tk.Toplevel):
    """한 행을 항목별로 편집하는 창. on_save(values) → 오류 문자열 또는 None."""

    def __init__(self, master, title, cols, values, on_save, readonly=(), fam="TkDefaultFont", help_map=None, extra_buttons=None):
        super().__init__(master)
        self.title(title)
        self.transient(master.winfo_toplevel())
        self.on_save, self.vars, self.texts = on_save, {}, {}
        help_map = help_map or COL_HELP
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(outer, highlightthickness=0, width=760 + (230 if extra_buttons else 0), height=min(560, 44 * len(cols) + 20))
        sb = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=canvas.yview)
        body = ttk.Frame(canvas)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-1 * (e.delta // 120), "units"))
        for i, c in enumerate(cols):
            ttk.Label(body, text=c, font=(fam, 11, "bold")).grid(row=i * 2, column=0, sticky="nw", padx=(0, 10), pady=(6, 0))
            v = values.get(c)
            v = "" if v is None else str(v)
            ro = c in readonly
            if c in LONG_COLS:
                t = tk.Text(body, width=60, height=3 if c != "요청 데이터" else 2, wrap=tk.WORD, font=(fam, 11))
                t.insert("1.0", v)
                if ro:
                    t.configure(state=tk.DISABLED, bg="#f5f5f5")
                t.grid(row=i * 2, column=1, sticky="w", pady=(6, 0))
                self.texts[c] = t
                if c in (extra_buttons or {}) and not ro:      # 예) 요청 데이터 → 입력 에디터
                    label, fn = extra_buttons[c]

                    def get(t=t):
                        return t.get("1.0", tk.END).strip()

                    def setter(v, t=t):
                        t.delete("1.0", tk.END)
                        t.insert("1.0", v)
                    ttk.Button(body, text=label, command=lambda fn=fn, g=get, st=setter: fn(g, st, self.current)
                               ).grid(row=i * 2, column=2, sticky="nw", padx=(6, 0), pady=(6, 0))
            else:
                var = tk.StringVar(value=v)
                if c in CHOICES and not ro:
                    w = ttk.Combobox(body, textvariable=var, values=CHOICES[c], width=58)
                else:
                    w = ttk.Entry(body, textvariable=var, width=60, state="readonly" if ro else "normal")
                w.grid(row=i * 2, column=1, sticky="w", pady=(6, 0))
                self.vars[c] = var
            h = help_map.get(c, "") + ("  (자동 계산·자동 입력 칸)" if ro else "")
            if h.strip():
                ttk.Label(body, text=h, foreground=COLORS["muted"], font=(fam, 9), wraplength=600
                          ).grid(row=i * 2 + 1, column=1, sticky="w")
        self.err = tk.Label(self, text="", fg=COLORS["bad"], font=(fam, 11, "bold"))
        self.err.pack(fill=tk.X, padx=12)
        bar = ttk.Frame(self, padding=(12, 0, 12, 12))
        bar.pack(fill=tk.X)
        ttk.Button(bar, text="저장", style="Primary.TButton", command=self._save).pack(side=tk.RIGHT)
        ttk.Button(bar, text="취소", command=self.destroy).pack(side=tk.RIGHT, padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Destroy>", lambda e: e.widget is self and self.unbind_all("<MouseWheel>"))
        self.update_idletasks()
        top = master.winfo_toplevel()
        x = top.winfo_rootx() + max(0, (top.winfo_width() - self.winfo_reqwidth()) // 2)
        y = top.winfo_rooty() + max(0, (top.winfo_height() - self.winfo_reqheight()) // 3)
        self.geometry(f"+{x}+{y}")
        self.after(100, self._grab)

    def _grab(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def current(self):
        vals = {c: v.get().strip() for c, v in self.vars.items()}
        vals.update({c: t.get("1.0", tk.END).strip() for c, t in self.texts.items()})
        return vals

    def _save(self):
        vals = {c: v.get().strip() for c, v in self.vars.items()}
        vals.update({c: t.get("1.0", tk.END).strip() for c, t in self.texts.items() if str(t.cget("state")) != "disabled"})
        vals = {c: (None if v == "" else v) for c, v in vals.items()}
        err = self.on_save(vals)
        if err:
            self.err.configure(text="⚠ " + err)
            return
        self.destroy()


class Grid(ttk.Frame):
    """Treeview 표. 행 색: 성공/적합/종료 초록, 실패/부적합 빨강, 미수행/미측정 주황."""

    def __init__(self, master, fam, height=14):
        super().__init__(master)
        self.tree = ttk.Treeview(self, show="headings", height=height, selectmode="extended")
        ys = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        xs = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree.tag_configure("ok", background=COLORS["row_ok"])
        self.tree.tag_configure("bad", background=COLORS["row_bad"])
        self.tree.tag_configure("warn", background=COLORS["row_warn"])
        self.fam = fam
        self.cols = []

    def load(self, cols, rows, widths=None, tag_fn=None):
        t = self.tree
        t.delete(*t.get_children())
        if cols != self.cols:
            t.configure(columns=cols)
            for c in cols:
                t.heading(c, text=c)
                w = (widths or {}).get(c) or max(70, min(260, 14 * len(c) + 20))
                t.column(c, width=w, stretch=False, anchor="w")
            self.cols = list(cols)
        for r in rows:
            vals = ["" if r.get(c) is None else str(r.get(c)).replace("\n", " ") for c in cols]
            t.insert("", tk.END, iid=str(r["_row"]), values=vals, tags=(tag_fn(r),) if tag_fn else ())

    def selected(self):
        return [int(i) for i in self.tree.selection()]


def row_tag(r):
    v = " ".join(str(r.get(k) or "") for k in ("수행 결과", "판정", "상태", "대사 결과"))
    if re.search(r"실패|부적합|불일치|재오픈", v):
        return "bad"
    if re.search(r"성공|적합|종료|일치", v):
        return "ok"
    if re.search(r"미수행|미측정|등록|조치중", v):
        return "warn"
    return ""


# ---------------------------------------------------------------------- 도움말 검색·챗봇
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
    qw, qb = _words(query), _bigrams(query)
    scored = []
    for tid, title, kw, body in helpdocs.TOPICS:
        low_kw, low_title, low_body = kw.lower(), title.lower(), body.lower()
        s = 0.0
        for w in qw:
            s += 3 * (w in low_kw) + 2 * (w in low_title) + min(low_body.count(w), 4) * 0.7
        s += 0.15 * len(qb & _bigrams(kw + title))
        scored.append((s, tid, title, body))
    scored.sort(key=lambda x: -x[0])
    return [x for x in scored[:n] if x[0] > 0.5], qw


def offline_answer(query):
    hits, qw = search_help(query)
    if not hits:
        return ("도움말에서 맞는 내용을 찾지 못했습니다. 다른 말로 물어보거나 '도움말' 목록을 봐 주세요.\n"
                "예) '대사', '타임아웃', '포트 닫힘', '불명', '동시 발사'")
    terms = next(b for t, _, _, b in helpdocs.TOPICS if t == "terms")
    defs = [ln for ln in terms.splitlines() if ln.startswith("- ") and any(w in ln.split(":", 1)[0].lower() for w in qw)]
    if defs and re.search(r"뭐|무엇|뜻|의미|란\b|이란", query):
        rest = [h[2] for h in hits if h[1] != "terms"]
        return "[용어 사전]\n" + "\n".join(defs[:3]) + ("\n\n관련 항목: " + ", ".join(rest) if rest else "")
    _, tid, title, body = hits[0]
    lines = body.strip().splitlines()
    picked = [ln for ln in lines if any(w in ln.lower() for w in qw)]
    if not picked or len(picked) > 14:
        picked = lines[:14]
    ans = f"[{title}]\n" + "\n".join(picked)
    if len(lines) > len(picked):
        ans += f"\n\n→ 전체 내용은 도움말의 '{title}'에 있습니다."
    if len(hits) > 1:
        ans += "\n관련 항목: " + ", ".join(h[2] for h in hits[1:])
    return ans


def chatbot_system(root):
    parts = [
        "너는 카드사 대내외 인터페이스(FEP·EAI) 테스트 도구 'metatest'의 도움말 챗봇이다.",
        "사용자는 QA를 처음 하는 사람이다. 한국어로, 쉬운 말로, 짧게(보통 10줄 이내) 답한다. 전문 용어는 처음 나올 때 풀어 쓴다.",
        "아래 도움말과 README를 근거로 답하고, 화면 왼쪽 메뉴의 어느 화면에서 어느 버튼을 누르면 되는지 구체적으로 알려 준다.",
        "근거에 없는 내용은 일반적인 카드사 FEP·EAI 테스트 관행으로 답하되 '일반적인 경우'라고 밝힌다. 모르면 모른다고 한다.",
        "샘플 서버의 응답코드·규칙은 가정값이므로 실제 프로젝트에서는 기관 규격을 따르라고 필요할 때 덧붙인다.",
        "", "# 도움말", helpdocs.all_text(),
    ]
    for p in (Path(root) / "README.md", Path(root) / "sample-server" / "README.md"):
        try:
            parts += ["", f"# {p.name}", p.read_text(encoding="utf-8")]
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


def text_view(master, fam, size=12, **kw):
    v = ScrolledText(master, font=(fam, size), wrap=tk.WORD, padx=10, pady=8, **kw)
    return v


def ask(title, msg):
    return messagebox.askyesno(title, msg)
