"""입력 에디터: 요청 입력을 JSON · XML · 전문 세 칸에 나란히 보여 주고, 어느 칸을 고쳐도 나머지 두 칸이 자동으로 바뀐다.
단건·다건(반복 행)·단건+다건 모두 된다. 1건 보내기 화면과 케이스 편집 창에서 연다."""
import json
import tkinter as tk
from tkinter import ttk

from . import layout as L
from . import msgformat as MF

FMTS = [("json", "JSON"), ("xml", "XML"), ("fixed", "전문 (고정길이)")]


def sample_row(fields, i=0):
    row = {}
    for f in fields:
        if L.is_list(f):
            row[f["name"]] = [sample_row(f.get("fields") or [], k) for k in range(2)]
            continue
        v = str(f.get("example", f.get("default", "")) or "")
        if not v:
            v = str(i + 1) if f.get("type", "AN").upper() == "N" else f"{f.get('label', f['name'])}{i + 1}"
        elif f.get("type", "AN").upper() == "N" and v.isdigit() and i:
            v = str(int(v) + i)
        row[f["name"]] = v
    return row


def template(layout, n_rows=2, common=(), keep=None):
    """레이아웃으로 입력 틀을 만든다. 반복 항목은 n_rows행. keep에 있는 단일 항목 값은 그대로 둔다."""
    keep = keep or {}
    out = {}
    for f in layout:
        if f.get("response") or f["name"] in common - {"test_flag"} and f["name"] not in keep:
            continue
        if L.is_list(f):
            out[f["name"]] = [sample_row(f.get("fields") or [], i) for i in range(n_rows)]
        elif f["name"] in keep:
            out[f["name"]] = keep[f["name"]]
        elif any(L.is_list(x) and x.get("count_field") == f["name"] for x in layout):
            out[f["name"]] = ""
        else:
            out[f["name"]] = str(f.get("example", f.get("default", "")) or "")
    return out


class InputEditor(tk.Toplevel):
    """ctx(if_id) → {"layout", "fmt"(실제로 보내는 형식), "enc", "root", "common", "struct"}
    on_apply(fields, if_id) 는 [적용]을 누르면 불린다 (fields에 _로 시작하는 특수 키도 포함)."""

    def __init__(self, master, ctx, if_id, fields=None, on_apply=None, if_ids=None, fam="TkDefaultFont", title="입력 에디터"):
        super().__init__(master)
        self.title(title)
        self.transient(master.winfo_toplevel())
        self.ctx_fn, self.on_apply, self.fam = ctx, on_apply, fam
        self._job, self._busy, self.src = None, False, "json"
        fields = dict(fields or {})
        self.extra = {k: v for k, v in fields.items() if str(k).startswith("_")}
        self.geometry("1280x640")

        top = ttk.Frame(self, padding=(10, 10, 10, 4))
        top.pack(fill=tk.X)
        ttk.Label(top, text="인터페이스").pack(side=tk.LEFT)
        self.v_if = tk.StringVar(value=if_id)
        cb = ttk.Combobox(top, textvariable=self.v_if, values=if_ids or [if_id], width=16)
        cb.pack(side=tk.LEFT, padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self._reload(keep_values=True))
        ttk.Label(top, text="반복 행 수").pack(side=tk.LEFT, padx=(12, 2))
        self.v_n = tk.StringVar(value="2")
        ttk.Spinbox(top, from_=0, to=999, textvariable=self.v_n, width=5).pack(side=tk.LEFT)
        ttk.Button(top, text="틀 새로 만들기", command=self.make_template).pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="＋ 행 추가", command=lambda: self.change_rows(+1)).pack(side=tk.LEFT)
        ttk.Button(top, text="－ 행 삭제", command=lambda: self.change_rows(-1)).pack(side=tk.LEFT, padx=6)
        self.info = tk.Label(top, text="", anchor="w", font=(fam, 10))
        self.info.pack(side=tk.LEFT, padx=10, fill=tk.X, expand=True)

        ttk.Label(self, text="세 칸 중 아무 칸이나 고치면 나머지 두 칸이 자동으로 바뀝니다. ★ = 이 인터페이스가 실제로 보내는 형식. "
                             "반복 건수 칸은 비워 두면 행 수로 자동 계산됩니다.",
                  foreground="#666", font=(fam, 9)).pack(anchor="w", padx=10)
        mid = ttk.Frame(self, padding=(10, 4))
        mid.pack(fill=tk.BOTH, expand=True)
        self.texts, self.frames = {}, {}
        for i, (fmt, name) in enumerate(FMTS):
            lf = ttk.LabelFrame(mid, text=name, padding=4)
            lf.grid(row=0, column=i, sticky="nsew", padx=4)
            mid.columnconfigure(i, weight=1)
            t = tk.Text(lf, wrap=tk.CHAR if fmt == "fixed" else tk.NONE, font=("Consolas", 10), undo=True, width=40)
            sb = ttk.Scrollbar(lf, orient=tk.VERTICAL, command=t.yview)
            t.configure(yscrollcommand=sb.set)
            sb.pack(side=tk.RIGHT, fill=tk.Y)
            t.pack(fill=tk.BOTH, expand=True)
            t.bind("<KeyRelease>", lambda e, f=fmt: self._edited(f))
            t.bind("<<Paste>>", lambda e, f=fmt: self.after(50, lambda: self._edited(f)))
            self.texts[fmt], self.frames[fmt] = t, lf
        mid.rowconfigure(0, weight=1)
        self.msg = tk.Label(self, text="", anchor="w", justify=tk.LEFT, font=(fam, 10), wraplength=1200)
        self.msg.pack(fill=tk.X, padx=12)
        bar = ttk.Frame(self, padding=(10, 4, 10, 10))
        bar.pack(fill=tk.X)
        if on_apply:
            ttk.Button(bar, text="적용", command=self.apply).pack(side=tk.RIGHT)
        ttk.Button(bar, text="닫기", command=self.destroy).pack(side=tk.RIGHT, padx=6)
        self.extra_lbl = ttk.Label(bar, text="", foreground="#666")
        self.extra_lbl.pack(side=tk.LEFT)
        self._reload(fields={k: v for k, v in fields.items() if not str(k).startswith("_")})
        self.after(100, self._grab)

    def _grab(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 상태
    def _reload(self, fields=None, keep_values=False):
        try:
            self.c = self.ctx_fn(self.v_if.get().strip())
        except Exception as e:
            self.info.configure(text=f"설정을 읽지 못했습니다: {e}", fg="#c62828")
            return
        lay = self.c["layout"]
        for fmt, name in FMTS:
            self.frames[fmt].configure(text=("★ " if fmt == self.c["fmt"] else "") + name)
        st = L.structure(lay, self.c.get("common", ())) if lay else "레이아웃 없음"
        lists = [f for f in lay if L.is_list(f)]
        self.info.configure(text=f"요청 구조: {st}" + (f"  ·  반복 항목: {', '.join(f.get('label', f['name']) + (f' 최대 {f.get('max')}건' if f.get('max') else '') for f in lists)}"
                                                    if lists else "  ·  반복 항목 없음 (단건)")
                            + ("" if lay else "  ·  전문 칸은 레이아웃이 있어야 만들 수 있음"), fg="#1565c0")
        self.extra_lbl.configure(text=("특수 키 그대로 유지: " + json.dumps(self.extra, ensure_ascii=False)) if self.extra else "")
        if keep_values:
            fields = self.current() or {}
        if not fields:
            fields = template(lay, int(self._n()), set(self.c.get("common", ())))
        self.render(fields, skip=None)

    def _n(self):
        try:
            return max(0, int(self.v_n.get()))
        except ValueError:
            return 2

    def current(self):
        """지금 편집 중인 칸(마지막으로 고친 칸)을 읽어 필드 사전으로."""
        return self._parse(self.src)[0]

    def _parse(self, fmt):
        text = self.texts[fmt].get("1.0", tk.END).strip()
        lay, enc = self.c["layout"], self.c.get("enc", "euc-kr")
        if not text:
            return {}, None
        try:
            if fmt == "json":
                d = json.loads(text)
                if not isinstance(d, dict):
                    return None, "JSON은 { } 로 감싼 객체여야 합니다"
                return {k: v for k, v in d.items() if not str(k).startswith("_")}, None
            if fmt == "xml":
                return MF.decode(text, "xml", lay, enc), None
            if not lay:
                return None, "레이아웃이 없어 전문을 읽을 수 없습니다"
            return MF.strip_zeros(lay, MF.decode(text.rstrip("\r\n").encode(enc), "fixed", lay, enc)), None
        except Exception as e:
            return None, f"{dict(FMTS)[fmt]} 읽기 오류: {e}"

    # ------------------------------------------------------------------ 동기화
    def _edited(self, fmt):
        if self._busy:
            return
        self.src = fmt
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(350, lambda: self._sync(fmt))

    def _sync(self, fmt):
        self._job = None
        fields, err = self._parse(fmt)
        if err:
            self.msg.configure(text="⚠ " + err + "  (고친 칸이 올바르게 되면 다른 칸이 다시 바뀝니다)", fg="#c62828")
            return
        self.render(fields, skip=fmt)

    def _counted(self, fields):
        """건수 칸을 행 수에 맞춘다 (특수 키 _mode: count_mismatch 는 보낼 때 처리)."""
        lay = self.c["layout"]
        f2 = dict(fields)
        for f in lay:
            if L.is_list(f) and f.get("count_field"):
                f2[f["count_field"]] = ""
        return L.fill_counts(lay, f2) if lay else f2

    def render(self, fields, skip=None):
        lay, enc, root = self.c["layout"], self.c.get("enc", "euc-kr"), self.c.get("root", "message")
        full = self._counted(fields or {})
        names = [f["name"] for f in lay]                 # 레이아웃 순서대로 (레이아웃에 없는 항목은 뒤에)
        full = {**{n: full[n] for n in names if n in full}, **{k: v for k, v in full.items() if k not in names}}
        warn = []
        self._busy = True
        try:
            for fmt, _ in FMTS:
                if fmt == skip:
                    continue
                if fmt == "fixed" and not lay:
                    out = "(레이아웃이 없어 전문을 만들 수 없음)"
                elif fmt == "fixed":
                    try:
                        out = L.build(lay, full, enc).decode(enc)
                    except L.LayoutError as e:
                        warn.append(f"전문: {e}")
                        out = L.build_loose(lay, full, enc).decode(enc, errors="replace")
                else:
                    out = MF.to_text(full, fmt, lay, enc, root, warn)
                t = self.texts[fmt]
                t.delete("1.0", tk.END)
                t.insert("1.0", out)
        finally:
            self._busy = False
        rows = {f.get("label", f["name"]): len(L.rows_of(full.get(f["name"]))) for f in lay if L.is_list(f)}
        size = ""
        if lay:
            try:
                size = f"전문 {len(L.build_loose(lay, full, enc))}바이트"
            except Exception:
                pass
        ok = not warn
        self.msg.configure(text=("✔ " if ok else "⚠ ") + "  ·  ".join(
            [x for x in [size, ", ".join(f"{k} {v}행" for k, v in rows.items())] if x] + warn),
            fg="#2e7d32" if ok else "#e65100")

    # ------------------------------------------------------------------ 버튼
    def make_template(self):
        keep = {k: v for k, v in (self.current() or {}).items() if not isinstance(v, list)}
        self.render(template(self.c["layout"], self._n(), set(self.c.get("common", ())), keep))

    def change_rows(self, d):
        fields = self.current()
        if fields is None:
            return
        lay = self.c["layout"]
        lists = [f for f in lay if L.is_list(f)]
        if not lists:
            self.msg.configure(text="⚠ 이 인터페이스 요청에는 반복 항목이 없습니다. 인터페이스 목록의 요청 구조를 다건 또는 단건+다건으로 바꾸고 "
                                    "'반복 항목' 칸에 반복할 항목을 적으세요 (레이아웃에 type: LIST를 써도 됨).", fg="#e65100")
            return
        for f in lists:
            rows = [dict(r) for r in L.rows_of(fields.get(f["name"]))]
            if d > 0:
                rows.append(dict(rows[-1]) if rows else sample_row(f.get("fields") or [], 0))
                for sf in f.get("fields") or []:          # 번호처럼 보이는 숫자 칸은 1 늘림
                    v = str(rows[-1].get(sf["name"], ""))
                    if len(rows) > 1 and sf.get("type", "AN").upper() == "N" and v.isdigit():
                        rows[-1][sf["name"]] = str(int(v) + 1)
            elif rows:
                rows.pop()
            fields[f["name"]] = rows
        self.v_n.set(str(len(L.rows_of(fields.get(lists[0]["name"])))))
        self.render(fields)

    def apply(self):
        fields, err = self._parse(self.src)
        if err or fields is None:
            self.msg.configure(text="⚠ " + (err or "입력을 읽지 못했습니다"), fg="#c62828")
            return
        out = dict(fields)
        out.update(self.extra)
        self.on_apply(out, self.v_if.get().strip())
        self.destroy()
