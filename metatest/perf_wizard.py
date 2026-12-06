"""성능 시나리오 쉬운 설정 화면 (QA 초보용 마법사).

① 무엇을 보낼까 (인터페이스 1개 / 여러 개 섞기 + 비율)
② 얼마나 보낼까 (초당 건수 / 동시 사용자)
③ 얼마 동안 보낼까
④ 무엇을 확인할까 (기준값)
위쪽 템플릿 버튼을 누르면 ②③④가 한 번에 채워진다. 저장하면 성능테스트 표의 한 줄이 된다.
"""
import tkinter as tk
from tkinter import messagebox, ttk

from . import db as DB
from .gui_common import COLORS, tip
from .loadgen import is_single, parse_targets
from .performance import USER_MODE, TPS_MODE, is_user_mode, parse_duration, parse_ramp

# (버튼 이름, 유형, 설명, 값)  값: mode, level(목표 대비), minutes, ramp(단계 증가), users, uramp, loops
TEMPLATES = [
    ("기준선", "기준선", "거래가 적을 때(목표의 10%) 기본 응답시간을 잰다. 다른 시나리오와 비교하는 출발점",
     dict(mode="tps", level=0.1, minutes=10)),
    ("평소", "평시 부하", "평소 거래량(목표의 50%)을 30분 동안 버티는지",
     dict(mode="tps", level=0.5, minutes=30)),
    ("목표(피크)", "피크 부하", "가장 바쁠 때 거래량(목표 TPS 그대로)을 30분 동안 기준 안에서 처리하는지",
     dict(mode="tps", level=1.0, minutes=30)),
    ("조금씩 늘리기", "단계 증가", "목표의 50%에서 시작해 5분마다 25%씩 올려 어디서 기준을 넘는지(한계점) 찾는다",
     dict(mode="tps", level=2.0, minutes=5, ramp=True)),
    ("갑자기 몰리기", "순간 폭주", "준비 시간 없이 많은 사용자가 한꺼번에 몰릴 때 오류 없이 버티는지",
     dict(mode="user", users=None, uramp=0, loops=5)),
    ("오래 버티기", "장시간 안정성", "목표의 70%로 2시간 동안 느려지거나 메모리가 새는 곳이 없는지",
     dict(mode="tps", level=0.7, minutes=120)),
    ("동시 사용자", "동시 사용자", "JMeter 방식: 100명이 10초 동안 차례로 들어와 1명당 10번씩 보낸다",
     dict(mode="user", users=100, uramp=10, loops=10)),
]


def _num(v, d=0.0):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return d


def _fmt(x):
    x = float(x)
    return str(int(x)) if x.is_integer() else f"{x:g}"


class PerfWizard(tk.Toplevel):
    def __init__(self, app, rowid=None, values=None):
        super().__init__(app)
        self.app, self.db, self.rowid = app, app.db, rowid
        self.grp = app.st.get("group") or DB.DEFAULT_GROUP
        self.values = dict(values or {})
        self.title("🧭 성능 테스트 쉬운 설정" + (" – 고치기" if rowid else " – 새 시나리오"))
        self.geometry("980x860")
        self.transient(app)
        sets = dict(self.db.settings(DB.SHEET_PERF, self.grp) or [])
        self.target = _num(self._set(sets, "목표", "TPS"), 200) or 200

        outer = ttk.Frame(self)
        outer.pack(fill=tk.BOTH, expand=True)
        cv = tk.Canvas(outer, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        body = ttk.Frame(cv, padding=12)
        body.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=body, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.bind("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / 120), "units"))
        self.bind("<Button-4>", lambda e: cv.yview_scroll(-3, "units"))
        self.bind("<Button-5>", lambda e: cv.yview_scroll(3, "units"))

        # ---------- 템플릿
        tf = ttk.LabelFrame(body, text="한 번 클릭으로 채우기 (고른 뒤 아래에서 고쳐도 됩니다)", padding=8)
        tf.pack(fill=tk.X)
        for i, (lbl, kind, desc, _) in enumerate(TEMPLATES):
            b = ttk.Button(tf, text=lbl, command=lambda i=i: self.apply_template(i))
            b.grid(row=0, column=i, padx=3, sticky="we")
            tip(b, f"{kind}: {desc}")
        self.lbl_tpl = ttk.Label(tf, text="버튼에 마우스를 올리면 설명이 나옵니다.", foreground=COLORS["muted"])
        self.lbl_tpl.grid(row=1, column=0, columnspan=len(TEMPLATES), sticky="w", pady=(6, 0))

        # ---------- 이름
        nf = ttk.Frame(body)
        nf.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(nf, text="시나리오 ID").pack(side=tk.LEFT)
        self.v_id = tk.StringVar(value=self.values.get("시나리오 ID") or app._next_id(DB.SHEET_PERF))
        ttk.Entry(nf, textvariable=self.v_id, width=10).pack(side=tk.LEFT, padx=(4, 14))
        ttk.Label(nf, text="이름(유형)").pack(side=tk.LEFT)
        self.v_kind = tk.StringVar(value=self.values.get("유형") or "")
        ttk.Entry(nf, textvariable=self.v_kind, width=30).pack(side=tk.LEFT, padx=4)

        # ---------- ① 무엇을
        f1 = ttk.LabelFrame(body, text="① 무엇을 보낼까?", padding=8)
        f1.pack(fill=tk.X, pady=(10, 0))
        self.v_what = tk.StringVar(value="mix")
        for val, txt, hint in (("one", "인터페이스 1개만", "한 거래만 집중해서 (그 거래 혼자서도 빠른지)"),
                               ("mix", "여러 인터페이스 섞기", "실제 운영처럼 여러 거래를 비율대로 섞어서"),
                               ("cfg", "설정 파일 기본 구성", "고르지 않음: config 파일의 performance.mix 사용 (예전 방식)")):
            r = ttk.Radiobutton(f1, text=txt, value=val, variable=self.v_what, command=self._what_changed)
            r.pack(anchor="w")
            tip(r, hint)
        self.if_box = ttk.Frame(f1)
        self.if_box.pack(fill=tk.X, pady=(6, 0))
        bb = ttk.Frame(f1)
        bb.pack(fill=tk.X, pady=(4, 0))
        self.btn_all = ttk.Button(bb, text="모두 고르기", command=lambda: self._check_all(True))
        self.btn_all.pack(side=tk.LEFT)
        self.btn_none = ttk.Button(bb, text="모두 빼기", command=lambda: self._check_all(False))
        self.btn_none.pack(side=tk.LEFT, padx=4)
        self.btn_even = ttk.Button(bb, text="비율 똑같이", command=self._even)
        self.btn_even.pack(side=tk.LEFT)
        self.lbl_mix = ttk.Label(f1, text="", foreground=COLORS["primary"])
        self.lbl_mix.pack(anchor="w", pady=(4, 0))
        self._build_if_rows()

        # ---------- ② 얼마나
        f2 = ttk.LabelFrame(body, text="② 얼마나 보낼까?", padding=8)
        f2.pack(fill=tk.X, pady=(10, 0))
        self.v_mode = tk.StringVar(value="tps")
        ttk.Radiobutton(f2, text="초당 건수(TPS): 1초에 몇 건 보낼지 정한다", value="tps", variable=self.v_mode,
                        command=self._refresh).grid(row=0, column=0, columnspan=6, sticky="w")
        self.v_tps = tk.StringVar(value=_fmt(self.target))
        ttk.Label(f2, text="     1초에").grid(row=1, column=0, sticky="e")
        self.e_tps = ttk.Entry(f2, textvariable=self.v_tps, width=8)
        self.e_tps.grid(row=1, column=1, sticky="w", padx=4)
        ttk.Label(f2, text="건").grid(row=1, column=2, sticky="w")
        self.lbl_tps = ttk.Label(f2, text="", foreground=COLORS["muted"])
        self.lbl_tps.grid(row=1, column=3, columnspan=3, sticky="w", padx=8)
        ttk.Radiobutton(f2, text="동시 사용자(JMeter 방식): 몇 명이 동시에 보낼지 정한다", value="user", variable=self.v_mode,
                        command=self._refresh).grid(row=2, column=0, columnspan=6, sticky="w", pady=(8, 0))
        self.v_users, self.v_uramp, self.v_loops, self.v_think = (tk.StringVar(value=x) for x in ("100", "10", "10", "0"))
        self.user_entries = []
        for i, (lbl, var, unit, hint) in enumerate((
                ("동시 사용자 수", self.v_users, "명", "JMeter 쓰레드 수. 각자 '보내고 → 응답 받고 → 또 보내기'"),
                ("다 채우는 시간", self.v_uramp, "초", "JMeter Ramp-up. 0이면 한꺼번에 시작"),
                ("1명당 보낼 횟수", self.v_loops, "회", "JMeter 루프. 0이면 ③의 시간 동안 계속"),
                ("생각 시간", self.v_think, "ms", "응답 받고 다음 거래까지 쉬는 시간 (보통 0)"))):
            ttk.Label(f2, text="     " + lbl).grid(row=3 + i, column=0, sticky="e")
            e = ttk.Entry(f2, textvariable=var, width=8)
            e.grid(row=3 + i, column=1, sticky="w", padx=4)
            self.user_entries.append(e)
            ttk.Label(f2, text=unit).grid(row=3 + i, column=2, sticky="w")
            ttk.Label(f2, text=hint, foreground=COLORS["muted"]).grid(row=3 + i, column=3, columnspan=3, sticky="w", padx=8)
        self.lbl_user = ttk.Label(f2, text="", foreground=COLORS["primary"])
        self.lbl_user.grid(row=7, column=0, columnspan=6, sticky="w", pady=(4, 0))

        # ---------- ③ 얼마 동안
        f3 = ttk.LabelFrame(body, text="③ 얼마 동안 보낼까?", padding=8)
        f3.pack(fill=tk.X, pady=(10, 0))
        self.v_min = tk.StringVar(value="30")
        ttk.Label(f3, text="").grid(row=0, column=0)
        self.e_min = ttk.Entry(f3, textvariable=self.v_min, width=8)
        self.e_min.grid(row=0, column=1, sticky="w")
        ttk.Label(f3, text="분 동안").grid(row=0, column=2, sticky="w", padx=4)
        self.v_ramp = tk.BooleanVar(value=False)
        self.chk_ramp = ttk.Checkbutton(f3, text="조금씩 늘리기 (목표의 50%에서 시작해 위 시간마다 25%씩 올림, ②의 건수까지)",
                                        variable=self.v_ramp, command=self._refresh)
        self.chk_ramp.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.lbl_dur = ttk.Label(f3, text="", foreground=COLORS["muted"])
        self.lbl_dur.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # ---------- ④ 무엇을 확인할까
        f4 = ttk.LabelFrame(body, text=f"④ 무엇을 확인할까? (합격 기준 – '{self.grp}' 그룹 공통, 바꾸면 그룹의 모든 시나리오에 적용)", padding=8)
        f4.pack(fill=tk.X, pady=(10, 0))
        self.crit = {}
        rows = [("목표 TPS (피크)", "목표", "TPS", "가장 바쁠 때 1초 거래 수. ②의 '목표의 몇 %' 계산에 씀"),
                ("평균 응답시간 기준 (ms)", "평균", None, "평균이 이것보다 작아야 합격. 예) 300 = 0.3초"),
                ("95% 응답시간 기준 (ms)", "95%", None, "100건 중 95건이 이 안에 와야 합격. 느린 몇 건을 잡아냄"),
                ("허용 오류율", "오류율", None, "0.001 = 1000건 중 1건까지 실패 허용"),
                ("CPU 최대 사용률 기준", "CPU", None, "0.7 = 70%. CPU 측정 명령을 설정했을 때만 봄")]
        for i, (label, k1, k2, hint) in enumerate(rows):
            key = next((k for k in sets if k1 in k and (k2 is None or k2 in k)), label)
            ttk.Label(f4, text=label).grid(row=i, column=0, sticky="e")
            v = tk.StringVar(value="" if sets.get(key) is None else _fmt(sets.get(key)) if isinstance(sets.get(key), (int, float))
                             else str(sets.get(key)))
            ttk.Entry(f4, textvariable=v, width=10).grid(row=i, column=1, sticky="w", padx=4)
            ttk.Label(f4, text=hint, foreground=COLORS["muted"]).grid(row=i, column=2, sticky="w", padx=8)
            self.crit[key] = v
        ttk.Label(f4, text="확인할 내용 (메모)").grid(row=len(rows), column=0, sticky="e", pady=(6, 0))
        self.v_note = tk.StringVar(value=self.values.get("확인 내용") or "")
        ttk.Entry(f4, textvariable=self.v_note, width=80).grid(row=len(rows), column=1, columnspan=2, sticky="we", padx=4, pady=(6, 0))

        # ---------- 요약 + 버튼
        self.lbl_sum = ttk.Label(body, text="", wraplength=900, foreground=COLORS["good_d"], font=("", 11, "bold"))
        self.lbl_sum.pack(fill=tk.X, pady=(12, 4))
        self.lbl_err = ttk.Label(body, text="", foreground=COLORS["bad"], wraplength=900)
        self.lbl_err.pack(fill=tk.X)
        bf = ttk.Frame(body)
        bf.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(bf, text="💾 저장", style="Primary.TButton", command=lambda: self.save(None)).pack(side=tk.LEFT)
        tip(ttk.Button(bf, text="▶ 저장하고 빠른 점검 (1%)", command=lambda: self.save(0.01)),
            "설계 시간의 1%만 돌려 설정이 맞는지 몇십 초 안에 확인 (판정은 참고용, '짧은 실행'으로 표시)").pack(side=tk.LEFT, padx=6)
        tip(ttk.Button(bf, text="▶ 저장하고 실제 측정", command=lambda: self.save(1.0)),
            "설계대로 전체 시간을 돌린다 (오래 걸림)").pack(side=tk.LEFT)
        ttk.Button(bf, text="닫기", command=self.destroy).pack(side=tk.RIGHT)
        tip(ttk.Button(bf, text="표 칸으로 직접 고치기", command=self._raw), "모든 칸을 그대로 보여 주는 예전 입력 창 (익숙한 분용)"
            ).pack(side=tk.RIGHT, padx=6)

        for v in (self.v_tps, self.v_users, self.v_uramp, self.v_loops, self.v_think, self.v_min):
            v.trace_add("write", lambda *a: self._refresh())
        self._load_values()
        self._refresh()

    # ------------------------------------------------------------------ 인터페이스 목록
    @staticmethod
    def _set(sets, *kw):
        return next((v for k, v in sets.items() if all(x in k for x in kw)), None)

    def _build_if_rows(self):
        rows = self.db.rows(DB.SHEET_IFS, group=self.grp)[1]
        miss = self.app._http_missing_ids(rows)
        self.if_vars = {}
        hdr = ttk.Frame(self.if_box)
        hdr.pack(fill=tk.X)
        ttk.Label(hdr, text="보낼지", width=7).pack(side=tk.LEFT)
        ttk.Label(hdr, text="비율", width=7).pack(side=tk.LEFT)
        ttk.Label(hdr, text="인터페이스", width=40).pack(side=tk.LEFT)
        if not rows:
            ttk.Label(self.if_box, text="이 그룹에 인터페이스가 없습니다. 인터페이스 목록을 먼저 채우세요.",
                      foreground=COLORS["bad"]).pack(anchor="w")
        lst = ttk.Frame(self.if_box)
        lst.pack(fill=tk.X)
        for r in rows:
            iid = str(r.get("인터페이스 ID") or "").strip()
            if not iid or iid.startswith("["):
                continue
            bad = iid in miss
            off = str(r.get("확인 상태") or "") == "제외" or str(r.get("연계 방식") or "동기") != "동기"
            line = ttk.Frame(lst)
            line.pack(fill=tk.X)
            on, w = tk.BooleanVar(value=False), tk.StringVar(value="1")
            cb = ttk.Checkbutton(line, variable=on, width=4, command=lambda i=iid: self._toggled(i))
            cb.pack(side=tk.LEFT, padx=(14, 0))
            e = ttk.Entry(line, textvariable=w, width=6)
            e.pack(side=tk.LEFT, padx=(8, 8))
            w.trace_add("write", lambda *a: self._refresh())
            why = " ⛔ 엔드포인트·HTTP 메서드 없음 (실행 안 됨)" if bad else (" (비동기·배치·제외: 부하 대상 아님)" if off else "")
            ttk.Label(line, text=f"{iid}  {r.get('인터페이스명') or ''}  [{r.get('구분') or ''} {r.get('연계 방식') or ''}]{why}",
                      foreground=COLORS["bad"] if bad else (COLORS["muted"] if off else "")).pack(side=tk.LEFT)
            if bad:
                cb.state(["disabled"])
            self.if_vars[iid] = (on, w, e, cb, bad)

    def _toggled(self, iid):
        if self.v_what.get() == "one" and self.if_vars[iid][0].get():
            for k, (on, *_r) in self.if_vars.items():
                if k != iid:
                    on.set(False)
        if self.v_what.get() == "cfg":
            self.v_what.set("mix")
            self._what_changed()
        self._refresh()

    def _check_all(self, flag):
        if flag and self.v_what.get() == "one":
            self.v_what.set("mix")
        for on, _w, _e, _cb, bad in self.if_vars.values():
            on.set(flag and not bad)
        self._what_changed()

    def _even(self):
        for on, w, *_r in self.if_vars.values():
            w.set("1")
        self._refresh()

    def _what_changed(self):
        what = self.v_what.get()
        if what == "one":
            ons = [k for k, v in self.if_vars.items() if v[0].get()]
            for k in ons[1:]:
                self.if_vars[k][0].set(False)
        for on, w, e, cb, bad in self.if_vars.values():
            e.state(["disabled"] if what != "mix" else ["!disabled"])
            cb.state(["disabled"] if what == "cfg" or bad else ["!disabled"])
        for b in (self.btn_all, self.btn_none, self.btn_even):
            b.state(["disabled"] if what != "mix" else ["!disabled"])
        self._refresh()

    def picked(self):
        out = []
        for iid, (on, w, *_r) in self.if_vars.items():
            if on.get():
                out.append((iid, _num(w.get(), 0) if self.v_what.get() == "mix" else 1.0))
        return [(i, w) for i, w in out if w > 0]

    # ------------------------------------------------------------------ 값 채우기
    def apply_template(self, i):
        lbl, kind, desc, t = TEMPLATES[i]
        self.v_kind.set(kind)
        self.v_note.set(desc)
        self.lbl_tpl.configure(text=f"'{lbl}' 템플릿을 채웠습니다: {desc}")
        if t["mode"] == "tps":
            self.v_mode.set("tps")
            self.v_tps.set(_fmt(round(self.target * t["level"], 1)))
            self.v_min.set(_fmt(t["minutes"]))
            self.v_ramp.set(bool(t.get("ramp")))
        else:
            self.v_mode.set("user")
            self.v_users.set(_fmt(t["users"] or max(10, round(self.target))))
            self.v_uramp.set(_fmt(t["uramp"]))
            self.v_loops.set(_fmt(t["loops"]))
            self.v_think.set("0")
            self.v_ramp.set(False)
        self._refresh()

    def _load_values(self):
        v = self.values
        targets = parse_targets(v.get("보낼 인터페이스 (비율)"))
        if targets:
            self.v_what.set("one" if is_single(v.get("보낼 대상")) else "mix")
            for iid, w in targets:
                if iid in self.if_vars and not self.if_vars[iid][4]:
                    self.if_vars[iid][0].set(True)
                    self.if_vars[iid][1].set(_fmt(w))
        elif v.get("시나리오 ID"):
            self.v_what.set("cfg")
        self._what_changed()
        if not v.get("시나리오 ID"):
            return
        dur = str(v.get("지속 시간·방법") or "")
        if is_user_mode(v.get("부하 방식")):
            self.v_mode.set("user")
            for var, col in ((self.v_users, "동시 사용자 수"), (self.v_uramp, "다 채우는 시간 (초)"),
                             (self.v_loops, "1명당 보낼 횟수"), (self.v_think, "생각 시간 (ms)")):
                if v.get(col) not in (None, ""):
                    var.set(_fmt(_num(v.get(col))))
        else:
            self.v_mode.set("tps")
            lvl = _num(v.get("부하 수준 (목표 대비)"), 1.0)
            self.v_tps.set(_fmt(round(self.target * lvl, 1)))
        if dur:
            self.v_min.set(_fmt(round(parse_duration(dur) / 60, 2)))
            self.v_ramp.set(bool(parse_ramp(dur)))

    # ------------------------------------------------------------------ 설명·검사
    def _refresh(self):
        if not hasattr(self, "lbl_sum"):
            return
        user = self.v_mode.get() == "user"
        for e in self.user_entries:
            e.state(["!disabled"] if user else ["disabled"])
        self.e_tps.state(["disabled"] if user else ["!disabled"])
        self.chk_ramp.state(["disabled"] if user else ["!disabled"])
        tps = _num(self.v_tps.get())
        self.lbl_tps.configure(text=f"= 목표 {_fmt(self.target)}TPS의 {tps / self.target:.0%}" if self.target else "")
        users, uramp, loops = int(_num(self.v_users.get(), 0)), _num(self.v_uramp.get()), int(_num(self.v_loops.get()))
        if users > 0:
            per = f"1초에 {_fmt(round(users / uramp, 1))}명씩 늘어" if uramp else "모두 한꺼번에 시작해"
            self.lbl_user.configure(text=f"→ {users}명이 {_fmt(uramp)}초 동안 {per} " +
                                    (f"1명당 {loops}번 = 총 {users * loops:,}건" if loops else "③의 시간 동안 계속 보냄"))
        mins = _num(self.v_min.get())
        dur_used = not user or loops == 0
        self.e_min.state(["!disabled"] if dur_used else ["disabled"])
        if user and loops:
            self.lbl_dur.configure(text="1명당 보낼 횟수를 정했으므로 시간은 쓰지 않습니다 (다 보내면 끝)")
        elif self.v_ramp.get() and not user:
            steps = max(1, round((tps / self.target - 0.5) / 0.25)) + 1 if self.target else 1
            self.lbl_dur.configure(text=f"→ 50%부터 {_fmt(mins)}분마다 25%씩, 약 {steps}단계 = 약 {_fmt(steps * mins)}분")
        else:
            self.lbl_dur.configure(text=f"→ {_fmt(mins)}분 = {mins * 60:,.0f}초")
        # 요약 문장
        pk = self.picked()
        what = self.v_what.get()
        if what == "cfg":
            w_txt = "설정 파일의 기본 거래 구성을"
            self.lbl_mix.configure(text="설정 파일(config)의 performance.mix로 보냅니다.")
        elif not pk:
            w_txt = "(인터페이스를 고르세요)"
            self.lbl_mix.configure(text="보낼 인터페이스를 체크하세요." + (" 1개만 고를 수 있습니다." if what == "one" else ""))
        else:
            tot = sum(w for _, w in pk)
            parts = [f"{i} {w / tot:.0%}" for i, w in pk]
            self.lbl_mix.configure(text="→ " + ", ".join(parts) + (f"  (10건 보내면 {', '.join(f'{i} {w / tot * 10:.1f}건' for i, w in pk)})"
                                                                     if len(pk) > 1 else ""))
            w_txt = f"{pk[0][0]} 1개를" if len(pk) == 1 else f"인터페이스 {len(pk)}개를 섞어서"
        if user:
            h_txt = f"동시 사용자 {users}명이 {_fmt(uramp)}초에 걸쳐 들어와 " + (f"1명당 {loops}번 (총 {users * loops:,}건)" if loops
                                                                     else f"{_fmt(mins)}분 동안 계속")
        elif self.v_ramp.get():
            h_txt = f"목표의 50%에서 {_fmt(mins)}분마다 25%씩 늘려 1초에 {_fmt(tps)}건까지"
        else:
            h_txt = f"1초에 {_fmt(tps)}건씩 {_fmt(mins)}분 동안"
        self.lbl_sum.configure(text=f"요약: {w_txt} {h_txt} 보내고, 응답시간·오류율이 ④의 기준 안인지 봅니다.")
        self.lbl_err.configure(text=self._error() or "")

    def _error(self):
        if not self.v_id.get().strip():
            return "시나리오 ID를 채우세요. 예) PT-12"
        if self.v_what.get() != "cfg" and not self.picked():
            return "① 보낼 인터페이스를 1개 이상 고르세요 (섞기면 비율이 0보다 커야 함)."
        if self.v_mode.get() == "user":
            if _num(self.v_users.get()) < 1:
                return "② 동시 사용자 수는 1명 이상이어야 합니다."
            if _num(self.v_loops.get()) == 0 and _num(self.v_min.get()) <= 0:
                return "③ 1명당 횟수가 0(계속)이면 시간을 정해야 합니다."
        else:
            if _num(self.v_tps.get()) <= 0:
                return "② 1초에 보낼 건수는 0보다 커야 합니다."
            if _num(self.v_min.get()) <= 0:
                return "③ 시간은 0보다 커야 합니다."
        return None

    # ------------------------------------------------------------------ 저장
    def row_values(self):
        v = dict(self.values)
        user = self.v_mode.get() == "user"
        pk, what = self.picked(), self.v_what.get()
        mins = _num(self.v_min.get())
        dur = f"{_fmt(mins)}분" if mins else ""
        if self.v_ramp.get() and not user:
            dur = f"50%에서 {_fmt(mins)}분마다 25%p씩 증가"
        v.update({
            "시나리오 ID": self.v_id.get().strip(), "유형": self.v_kind.get().strip() or ("동시 사용자" if user else "부하"),
            "보낼 대상": "" if what == "cfg" else ("인터페이스 1개만" if what == "one" else "여러 인터페이스 섞기"),
            "보낼 인터페이스 (비율)": "" if what == "cfg" else ", ".join(f"{i} {_fmt(w)}" if what == "mix" else i for i, w in pk),
            "대상": "설정 파일 기본 구성" if what == "cfg" else (f"{pk[0][0]}만" if len(pk) == 1 else f"{len(pk)}개 섞기"),
            "부하 방식": USER_MODE if user else TPS_MODE,
            "지속 시간·방법": "" if (user and int(_num(self.v_loops.get()))) else dur,
            "확인 내용": self.v_note.get().strip(),
        })
        if user:
            v.update({"동시 사용자 수": int(_num(self.v_users.get())), "다 채우는 시간 (초)": _num(self.v_uramp.get()),
                      "1명당 보낼 횟수": int(_num(self.v_loops.get())), "생각 시간 (ms)": _num(self.v_think.get()) or None,
                      "부하 수준 (목표 대비)": None})
        else:
            v.update({"부하 수준 (목표 대비)": round(_num(self.v_tps.get()) / self.target, 4) if self.target else 1,
                      "동시 사용자 수": None, "다 채우는 시간 (초)": None, "1명당 보낼 횟수": None, "생각 시간 (ms)": None})
        v[DB.GROUP_COL] = v.get(DB.GROUP_COL) or self.grp
        for c in ("_row", "부하 TPS", "판정"):
            v.pop(c, None)
        return v

    def _raw(self):
        app, rowid, vals = self.app, self.rowid, (self.db.get_row(DB.SHEET_PERF, self.rowid) if self.rowid else self.row_values())
        self.destroy()
        app._dialog(DB.SHEET_PERF, rowid, vals, "성능 시나리오 – 표 칸으로 " + ("고치기" if rowid else "새 줄"))

    def save(self, scale):
        err = self._error()
        if err:
            messagebox.showwarning("확인해 주세요", err, parent=self)
            return
        vals = self.row_values()
        if self.db.key_exists(DB.SHEET_PERF, vals["시나리오 ID"], self.rowid, vals[DB.GROUP_COL]):
            messagebox.showwarning("확인해 주세요", f"'{vals['시나리오 ID']}'는 이미 있는 시나리오 ID입니다. 다른 ID를 쓰세요.", parent=self)
            return
        for k, var in self.crit.items():               # ④ 기준값 (그룹 공통)
            old = dict(self.db.settings(DB.SHEET_PERF, self.grp) or []).get(k)
            new = DB.num(var.get(), None) if var.get().strip() else None
            if isinstance(new, float) and new.is_integer():
                new = int(new)
            if str(old) != str(new) and new is not None:
                self.db.set_setting(DB.SHEET_PERF, k, new, group=self.grp)
        self.db.save_row(DB.SHEET_PERF, self.rowid, vals)
        self.app.log("GUI", f"성능 시나리오 저장 (쉬운 설정): {vals['시나리오 ID']} – {self.lbl_sum.cget('text')}")
        sid = vals["시나리오 ID"]
        self.destroy()
        self.app.open_table(DB.SHEET_PERF, "")
        self.app.refresh_summary()
        self.app.data_load()
        tree = self.app.grid_data.tree
        for item in tree.get_children():
            if str(self.db.get_row(DB.SHEET_PERF, int(item)).get("시나리오 ID")) == sid:
                tree.selection_set(item)
                tree.see(item)
        if scale is not None:
            self.app.run_perf_ids([sid], scale)
