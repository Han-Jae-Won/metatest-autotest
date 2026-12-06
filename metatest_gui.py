"""metatest 테스트 통제 GUI.

서버 기동·중지(로컬 jar / 도커 / 파이썬 모의 서버), 장애·결함 주입, 툴 명령 실행, 단건 전문 송신,
결과 보고서·전문 로그·원장 조회를 한 창에서 한다.

실행:  python metatest_gui.py      (Windows: gui.bat 더블클릭)
필요:  파이썬 3.10+ (tkinter 포함, Windows 기본 설치에 들어 있음), openpyxl, PyYAML
"""
import asyncio
import glob
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parent
SERVER_DIR = ROOT / "sample-server"
JAR = SERVER_DIR / "target" / "sample-fep-server.jar"
SETTINGS = ROOT / "gui_settings.json"
WIN = os.name == "nt"

MODES = ["샘플 서버 (로컬 jar)", "샘플 서버 (도커)", "파이썬 모의 서버"]
ENDPOINTS = [  # (표시 이름, 포트, 관리 포트 여부)
    ("FEP 전문", 9100, False), ("FEP 관리", 9101, True), ("EAI·조회 HTTP", 9102, False),
    ("가상 기관", 9200, False), ("기관 관리", 9201, True),
]
FEP_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "BUGDUP", "RACEDUP", "STATUS"]
INST_CMDS = ["NORMAL", "DOWN", "UP", "BLACKHOLE", "DROPREPLY", "STATUS"]
CMD_HELP = {
    "NORMAL": "정상화", "DOWN": "포트 닫기(회선 단절)", "UP": "포트 열기", "BLACKHOLE": "받고 응답 안 함",
    "DROPREPLY": "처리 후 응답 직전 끊기", "BUGDUP": "결함: 원장 이중 기록", "RACEDUP": "결함: 중복체크 틈",
    "STATUS": "상태 확인",
}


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


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("metatest 테스트 통제")
        self.geometry("1180x820")
        self.minsize(980, 680)
        if WIN:
            for f in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                try:
                    tk.font.nametofont(f).configure(family="맑은 고딕")
                except Exception:
                    pass
        self.out_q = queue.Queue()
        self.ui_q = queue.Queue()          # 다른 스레드에서 UI를 바꿀 때 (함수를 넣는다)
        self.servers = {}                  # 이름 → Proc (로컬 jar, 모의 서버)
        self.test_proc = None
        self.last_txn = None
        self.s = self._load_settings()

        self.v_cfg = tk.StringVar(value=self.s.get("config", str(ROOT / "config.sample-server.yaml")))
        self.v_xlsx = tk.StringVar(value=self.s.get("excel", str(ROOT / "samples" / "예시_테스트.xlsx")))
        self.v_mode = tk.StringVar(value=self.s.get("mode", MODES[0]))
        self.v_host = tk.StringVar(value=self.s.get("host", "127.0.0.1"))

        self._build_top()
        pw = ttk.PanedWindow(self, orient=tk.VERTICAL)
        pw.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        self.nb = ttk.Notebook(pw)
        pw.add(self.nb, weight=3)
        self._tab_server()
        self._tab_fault()
        self._tab_test()
        self._tab_single()
        self._tab_results()
        self._build_console(pw)

        self.after(100, self._drain)
        threading.Thread(target=self._status_loop, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ 공통
    def _load_settings(self):
        try:
            return json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        d = {"config": self.v_cfg.get(), "excel": self.v_xlsx.get(), "mode": self.v_mode.get(), "host": self.v_host.get()}
        try:
            SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _build_top(self):
        f = ttk.Frame(self, padding=6)
        f.pack(fill=tk.X)
        ttk.Label(f, text="설정 파일").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.v_cfg).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(f, text="찾기", command=lambda: self._pick(self.v_cfg, [("설정", "*.yaml *.yml *.json")])).grid(row=0, column=2)
        ttk.Label(f, text="테스트 엑셀").grid(row=1, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.v_xlsx).grid(row=1, column=1, sticky="ew", padx=4)
        ttk.Button(f, text="찾기", command=lambda: self._pick(self.v_xlsx, [("엑셀", "*.xlsx")])).grid(row=1, column=2)
        ttk.Label(f, text="대상 서버").grid(row=0, column=3, sticky="e", padx=(12, 4))
        cb = ttk.Combobox(f, textvariable=self.v_mode, values=MODES, state="readonly", width=20)
        cb.grid(row=0, column=4, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._mode_changed())
        ttk.Label(f, text="서버 주소").grid(row=1, column=3, sticky="e", padx=(12, 4))
        ttk.Entry(f, textvariable=self.v_host, width=22).grid(row=1, column=4, sticky="w")
        f.columnconfigure(1, weight=1)

    def _pick(self, var, types):
        p = filedialog.askopenfilename(initialdir=str(Path(var.get()).parent if var.get() else ROOT), filetypes=types)
        if p:
            var.set(p)
            self._save_settings()

    def _mode_changed(self):
        mode = self.v_mode.get()
        if mode == MODES[2] and "sample-server" in self.v_cfg.get():
            self.v_cfg.set(str(ROOT / ("config.yaml" if (ROOT / "config.yaml").exists() else "config.example.yaml")))
        elif mode != MODES[2] and "sample-server" not in self.v_cfg.get():
            self.v_cfg.set(str(ROOT / "config.sample-server.yaml"))
        self._save_settings()
        self.log("GUI", f"대상 서버: {mode}, 설정 파일: {self.v_cfg.get()}")

    def _build_console(self, pw):
        f = ttk.LabelFrame(pw, text="실행 출력")
        pw.add(f, weight=2)
        bar = ttk.Frame(f)
        bar.pack(fill=tk.X)
        ttk.Button(bar, text="지우기", command=lambda: self.console.delete("1.0", tk.END)).pack(side=tk.RIGHT)
        self.v_follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="자동 스크롤", variable=self.v_follow).pack(side=tk.RIGHT)
        self.console = ScrolledText(f, height=12, font=("Consolas" if WIN else "Monospace", 9))
        self.console.pack(fill=tk.BOTH, expand=True)
        for tag, color in (("err", "#c00000"), ("ok", "#007000"), ("gui", "#1f4e9c")):
            self.console.tag_configure(tag, foreground=color)

    def log(self, src, line):
        self.out_q.put((src, line))

    def _drain(self):
        try:
            while True:
                src, line = self.out_q.get_nowait()
                tag = "gui" if src == "GUI" else ("err" if any(k in line for k in ("ERROR", "실패", "오류", "Exception")) else
                                                  ("ok" if "성공" in line or "일치" in line else None))
                self.console.insert(tk.END, f"[{src}] {line}\n", tag)
                if self.v_follow.get():
                    self.console.see(tk.END)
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

    # ------------------------------------------------------------------ 1. 서버
    def _tab_server(self):
        t = ttk.Frame(self.nb, padding=10)
        self.nb.add(t, text=" 서버 ")
        btn = ttk.Frame(t)
        btn.pack(fill=tk.X)
        ttk.Button(btn, text="▶ 서버 시작", command=self.start_servers).pack(side=tk.LEFT)
        ttk.Button(btn, text="■ 서버 중지", command=self.stop_servers).pack(side=tk.LEFT, padx=6)
        ttk.Button(btn, text="도커 로그 보기", command=self.docker_logs).pack(side=tk.LEFT, padx=6)
        ttk.Button(btn, text="jar 빌드 (mvn package)", command=self.build_jar).pack(side=tk.LEFT, padx=6)

        g = ttk.LabelFrame(t, text="포트 상태 (3초마다 확인)", padding=8)
        g.pack(fill=tk.X, pady=10)
        self.st_labels = {}
        for i, (name, port, _) in enumerate(ENDPOINTS):
            ttk.Label(g, text=f"{name} :{port}", width=18).grid(row=i, column=0, sticky="w")
            lb = tk.Label(g, text="확인 중", width=8, bg="#bbbbbb", fg="white")
            lb.grid(row=i, column=1, padx=4, pady=2)
            info = ttk.Label(g, text="")
            info.grid(row=i, column=2, sticky="w")
            self.st_labels[port] = (lb, info)

        txt = ("대상 서버 방식\n"
               " · 샘플 서버 (로컬 jar): Java 21 필요. sample-server/target/sample-fep-server.jar 로 가상 기관 → FEP 순서로 띄운다.\n"
               "   jar가 없으면 'jar 빌드'를 누르거나, 공유 폴더의 sample-fep-server.jar 를 그 위치에 복사한다.\n"
               " · 샘플 서버 (도커): Docker Desktop 필요. sample-server 폴더에서 docker compose up -d --build (jar 필요).\n"
               " · 파이썬 모의 서버: python -m metatest simulate. 샘플 서버와 포트가 같아 동시에 띄울 수 없다.\n"
               "서버를 바꾸면 위의 설정 파일도 같이 바뀐다 (샘플 서버 = config.sample-server.yaml).")
        ttk.Label(t, text=txt, justify=tk.LEFT, foreground="#444").pack(anchor="w")

    def _status_loop(self):
        while True:
            host = self.v_host.get().strip() or "127.0.0.1"
            res = {}
            for _, port, is_admin in ENDPOINTS:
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
            lb.configure(text="열림" if up else "닫힘", bg="#2e7d32" if up else "#9e9e9e")
            il.configure(text=info)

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
        alt = ROOT.parent / "sample-fep-server.jar"      # 공유 폴더 배치: autotest/sample-fep-server.jar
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
        mode = self.v_mode.get()
        if mode == MODES[1]:
            self.run_cmd("docker", ["docker", "compose", "down"], SERVER_DIR)
        for name, p in list(self.servers.items()):
            if p.alive():
                self.log("GUI", f"{name} 중지")
                self.bg(p.stop)
        self.servers = {k: v for k, v in self.servers.items() if v.alive()}

    def docker_logs(self):
        self.run_cmd("docker", ["docker", "compose", "logs", "--tail", "100"], SERVER_DIR)

    def build_jar(self):
        mvn = "mvn.cmd" if WIN else "mvn"
        self.run_cmd("maven", [mvn, "-B", "package", "-DskipTests"], SERVER_DIR)

    def run_cmd(self, name, args, cwd, on_exit=None):
        try:
            return Proc(name, args, cwd, self.out_q, on_exit)
        except FileNotFoundError:
            self.log("GUI", f"'{args[0]}' 명령을 찾을 수 없습니다 (설치·PATH 확인)")

    # ------------------------------------------------------------------ 2. 장애 주입
    def _tab_fault(self):
        t = ttk.Frame(self.nb, padding=10)
        self.nb.add(t, text=" 장애·결함 주입 ")
        self.v_delay = tk.StringVar(value="3000")
        for col, (title, port, cmds) in enumerate((("FEP (관리 9101)", 9101, FEP_CMDS), ("가상 대외기관 (관리 9201)", 9201, INST_CMDS))):
            lf = ttk.LabelFrame(t, text=title, padding=8)
            lf.grid(row=0, column=col, sticky="nsew", padx=6)
            for i, c in enumerate(cmds):
                ttk.Button(lf, text=c, width=12, command=lambda c=c, p=port: self.admin(p, c)).grid(row=i, column=0, sticky="w", pady=1)
                ttk.Label(lf, text=CMD_HELP[c]).grid(row=i, column=1, sticky="w", padx=6)
            r = len(cmds)
            ttk.Button(lf, text="DELAY", width=12, command=lambda p=port: self.admin(p, f"DELAY {self.v_delay.get()}")).grid(row=r, column=0, sticky="w")
            fr = ttk.Frame(lf)
            fr.grid(row=r, column=1, sticky="w", padx=6)
            ttk.Entry(fr, textvariable=self.v_delay, width=7).pack(side=tk.LEFT)
            ttk.Label(fr, text="ms 응답 지연").pack(side=tk.LEFT)
        t.columnconfigure(0, weight=1)
        t.columnconfigure(1, weight=1)
        self.fault_result = ttk.Label(t, text="", foreground="#1f4e9c")
        self.fault_result.grid(row=1, column=0, columnspan=2, sticky="w", pady=8)
        txt = ("연습 예시\n"
               " · RACEDUP → 테스트 실행 탭에서 '동시 발사' → 응답은 정상인데 원장이 30행 (BURST_DOUBLE)\n"
               " · 기관 BLACKHOLE → 단건 전송 → 5초 뒤 68, 원장 UNKNOWN → 기관 NORMAL → 약 15초 뒤 재조회 배치가 확정\n"
               " · FEP DROPREPLY → 단건 전송(CONN_ERROR) → FEP NORMAL → '이 거래 재전송'으로 원거래 결과 확인\n"
               "파이썬 모의 서버는 FEP 관리(9101)만 있다.")
        ttk.Label(t, text=txt, justify=tk.LEFT, foreground="#444").grid(row=2, column=0, columnspan=2, sticky="w")

    def admin(self, port, command):
        host = self.v_host.get().strip() or "127.0.0.1"

        def work():
            try:
                r = admin_send(host, port, command)
            except OSError as e:
                r = f"연결 실패: {e}"
            self.log("관리", f"{host}:{port} {command} → {r}")
            self.ui(lambda: self.fault_result.configure(text=f"{port} {command} → {r}"))
        self.bg(work)

    # ------------------------------------------------------------------ 3. 테스트 실행
    def _tab_test(self):
        t = ttk.Frame(self.nb, padding=10)
        self.nb.add(t, text=" 테스트 실행 ")
        steps = ttk.LabelFrame(t, text="엑셀 기반 단계 (위 '테스트 엑셀'에 결과를 채운다. 실행 중에는 엑셀 파일을 닫아 두세요)", padding=8)
        steps.pack(fill=tk.X)
        for i, (cmd, label) in enumerate((("generate", "1→2 케이스 생성"), ("functional", "2 기능"), ("performance", "3 성능"),
                                          ("failover", "4 장애·복구"), ("all", "전체 (1~4)"))):
            ttk.Button(steps, text=label, width=16, command=lambda c=cmd: self.run_test(c)).grid(row=0, column=i, padx=3)
        opt = ttk.Frame(steps)
        opt.grid(row=1, column=0, columnspan=5, sticky="w", pady=(8, 0))
        self.v_scale = tk.StringVar(value="0.005")
        self.v_only = tk.StringVar()
        self.v_pending = tk.BooleanVar()
        ttk.Label(opt, text="성능 시간 배율 --scale").pack(side=tk.LEFT)
        ttk.Entry(opt, textvariable=self.v_scale, width=7).pack(side=tk.LEFT, padx=(4, 4))
        ttk.Label(opt, text="(1 = 시트 시간 그대로)").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Label(opt, text="특정 ID만 --only").pack(side=tk.LEFT)
        ttk.Entry(opt, textvariable=self.v_only, width=28).pack(side=tk.LEFT, padx=4)
        ttk.Checkbutton(opt, text="실패·미수행만 (--pending)", variable=self.v_pending).pack(side=tk.LEFT, padx=10)

        b = ttk.LabelFrame(t, text="동일 거래 동시 발사 (이중 처리 검출)", padding=8)
        b.pack(fill=tk.X, pady=8)
        self.v_bif = tk.StringVar(value="IF-FEP-001")
        self.v_bn = tk.StringVar(value="30")
        self.v_bdata = tk.StringVar(value='{"amount": 10000}')
        for lbl, var, w in (("인터페이스", self.v_bif, 14), ("건수", self.v_bn, 5), ("요청 데이터", self.v_bdata, 30)):
            ttk.Label(b, text=lbl).pack(side=tk.LEFT)
            ttk.Entry(b, textvariable=var, width=w).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Button(b, text="발사", command=self.run_burst).pack(side=tk.LEFT)

        e = ttk.LabelFrame(t, text="부하 스크립트 생성 (JMeter .jmx / k6)", padding=8)
        e.pack(fill=tk.X)
        self.v_outdir = tk.StringVar(value="loadtest")
        ttk.Label(e, text="저장 폴더").pack(side=tk.LEFT)
        ttk.Entry(e, textvariable=self.v_outdir, width=20).pack(side=tk.LEFT, padx=4)
        ttk.Button(e, text="생성", command=lambda: self.run_test("export-load")).pack(side=tk.LEFT, padx=6)

        c = ttk.Frame(t)
        c.pack(fill=tk.X, pady=10)
        ttk.Button(c, text="■ 실행 중지", command=self.stop_test).pack(side=tk.LEFT)
        self.test_state = ttk.Label(c, text="대기", foreground="#1f4e9c")
        self.test_state.pack(side=tk.LEFT, padx=10)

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
            messagebox.showerror("요청 데이터", f"JSON 형식 오류: {e}")
            return
        self._launch("burst", self._base("burst") + ["--if", self.v_bif.get(), "-n", self.v_bn.get(), "--data", self.v_bdata.get()])

    def _launch(self, name, args):
        self.log("GUI", "실행: " + " ".join(f'"{a}"' if " " in a else a for a in args[1:]))
        self.test_state.configure(text=f"{name} 실행 중…")
        t0 = time.time()

        def done(p, code):
            msg = f"{name} 종료 (코드 {code}, {time.time() - t0:.0f}초)"
            self.ui(lambda: (self.test_state.configure(text=msg), self.refresh_results()))
        self.test_proc = Proc(name, args, ROOT, self.out_q, done)

    def stop_test(self):
        if self.test_proc and self.test_proc.alive():
            self.log("GUI", "테스트 중지 요청 (단계마다 저장되므로 끝난 단계 결과는 남는다)")
            self.bg(self.test_proc.stop)

    # ------------------------------------------------------------------ 4. 단건 전송
    def _tab_single(self):
        t = ttk.Frame(self.nb, padding=10)
        self.nb.add(t, text=" 단건 전송 ")
        left = ttk.LabelFrame(t, text="요청", padding=8)
        left.pack(side=tk.LEFT, fill=tk.Y)
        self.f_vars = {}
        rows = [("if_id", "IF-FEP-001", None), ("msg_type", "0200", ["0200", "0201", "0420"]),
                ("txn_id", "{AUTO}", None), ("amount", "10000", None), ("card_no", "9410123456789012", None),
                ("test_flag", "", ["", "E1", "TO", "TA", "DL"])]
        for i, (k, v, choices) in enumerate(rows):
            ttk.Label(left, text=k).grid(row=i, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=v)
            self.f_vars[k] = var
            w = ttk.Combobox(left, textvariable=var, values=choices, width=24) if choices else ttk.Entry(left, textvariable=var, width=27)
            w.grid(row=i, column=1, sticky="w", padx=4)
        hint = ("if_id: IF-FEP-* = TCP 전문, IF-EAI-* = HTTP JSON (설정 파일 interfaces 기준)\n"
                "msg_type: 0200 승인 / 0201 재전송 / 0420 취소\n"
                "test_flag: E1 거절, TO 처리 후 무응답, TA 무처리·무응답, DL 2초 지연")
        ttk.Label(left, text=hint, justify=tk.LEFT, foreground="#444").grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=6)
        bf = ttk.Frame(left)
        bf.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="w")
        ttk.Button(bf, text="보내기", command=self.send_single).pack(side=tk.LEFT)
        ttk.Button(bf, text="이 거래 재전송", command=lambda: self.send_follow("0201")).pack(side=tk.LEFT, padx=4)
        ttk.Button(bf, text="이 거래 취소", command=lambda: self.send_follow("0420")).pack(side=tk.LEFT)
        bf2 = ttk.Frame(left)
        bf2.grid(row=len(rows) + 2, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Button(bf2, text="원장 조회", command=lambda: self.ledger_lookup(self.last_txn)).pack(side=tk.LEFT)
        ttk.Button(bf2, text="전문 로그 보기", command=lambda: self.log_search(self.last_txn)).pack(side=tk.LEFT, padx=4)

        right = ttk.LabelFrame(t, text="결과", padding=8)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0))
        self.single_out = ScrolledText(right, font=("Consolas" if WIN else "Monospace", 10))
        self.single_out.pack(fill=tk.BOTH, expand=True)

    def send_follow(self, mt):
        if not self.last_txn:
            messagebox.showinfo("거래 없음", "먼저 '보내기'로 원거래를 보내세요.")
            return
        self.f_vars["msg_type"].set(mt)
        self.f_vars["txn_id"].set(self.last_txn)
        self.f_vars["test_flag"].set("")
        self.send_single()
        self.f_vars["msg_type"].set("0200")
        self.f_vars["txn_id"].set("{AUTO}")

    def send_single(self):
        sys.path.insert(0, str(ROOT))
        from metatest.config import load_config, interface_conf
        from metatest.transport import make_client
        from metatest.txn import fill_fields
        try:
            cfg = load_config(self.v_cfg.get())
        except Exception as e:
            messagebox.showerror("설정 파일", str(e))
            return
        data = {k: v.get().strip() for k, v in self.f_vars.items() if k != "if_id"}
        if_id = self.f_vars["if_id"].get().strip() or "default"
        host = self.v_host.get().strip()

        def work():
            try:
                conf = interface_conf(cfg, if_id)
                if host and conf.get("host") in ("127.0.0.1", "localhost"):
                    conf["host"] = host
                fields = fill_fields(cfg, if_id, data)
                client = make_client(conf, cfg["layouts"])

                async def go():
                    try:
                        return await client.send(fields)
                    finally:
                        await client.close()
                res = asyncio.run(go())
            except Exception as e:
                self.ui(lambda: self._single_show(f"오류: {e}\n"))
                return
            tid = fields.get(cfg.get("protocol_fields", {}).get("txn_id_field", "txn_id"))
            self.last_txn = tid
            where = conf.get("url") or f"{conf.get('host')}:{conf.get('port')} (TCP)"
            lines = [f"=== {time.strftime('%H:%M:%S')} {if_id} → {where}",
                     f"요청: {json.dumps(fields, ensure_ascii=False)}",
                     f"결과: {res.status}  {res.elapsed_ms:.0f}ms  {res.detail}"]
            if res.fields:
                lines += [f"  {k:<10} = {v}" for k, v in res.fields.items()]
            lines.append("")
            self.log("단건", f"{if_id} txn={tid} → {res.status} {res.fields.get('resp_code', '')} {res.elapsed_ms:.0f}ms")
            self.ui(lambda: self._single_show("\n".join(lines) + "\n"))
        self.bg(work)

    def _single_show(self, text):
        self.single_out.insert(tk.END, text)
        self.single_out.see(tk.END)

    # ------------------------------------------------------------------ 5. 결과·로그
    def _tab_results(self):
        t = ttk.Frame(self.nb, padding=10)
        self.nb.add(t, text=" 결과·로그·원장 ")
        top = ttk.Frame(t)
        top.pack(fill=tk.X)
        ttk.Button(top, text="엑셀 열기", command=lambda: self.open_path(self.v_xlsx.get())).pack(side=tk.LEFT)
        ttk.Button(top, text="결과 폴더", command=lambda: self.open_path(ROOT / "results")).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="로그 폴더", command=lambda: self.open_path(SERVER_DIR / "logs")).pack(side=tk.LEFT)
        ttk.Separator(top, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)
        self.v_txn = tk.StringVar()
        ttk.Label(top, text="거래고유번호").pack(side=tk.LEFT)
        ttk.Entry(top, textvariable=self.v_txn, width=24).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="전문 로그 검색", command=lambda: self.log_search(self.v_txn.get())).pack(side=tk.LEFT)
        ttk.Button(top, text="원장 조회", command=lambda: self.ledger_lookup(self.v_txn.get())).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="원장 현황", command=self.ledger_stats).pack(side=tk.LEFT)
        ttk.Button(top, text="기관 대사", command=self.recon).pack(side=tk.LEFT, padx=4)

        pw = ttk.PanedWindow(t, orient=tk.HORIZONTAL)
        pw.pack(fill=tk.BOTH, expand=True, pady=8)
        lf = ttk.Frame(pw)
        pw.add(lf, weight=1)
        ttk.Label(lf, text="실행 보고서 (results)").pack(anchor="w")
        self.res_list = tk.Listbox(lf, width=28)
        self.res_list.pack(fill=tk.BOTH, expand=True)
        self.res_list.bind("<<ListboxSelect>>", lambda e: self._show_report())
        ttk.Button(lf, text="새로고침", command=self.refresh_results).pack(fill=tk.X)
        self.res_view = ScrolledText(pw, font=("Consolas" if WIN else "Monospace", 9))
        pw.add(self.res_view, weight=4)
        self.refresh_results()

    def view(self, title, text):
        self.nb.select(4)
        self.res_view.delete("1.0", tk.END)
        self.res_view.insert(tk.END, f"### {title}\n\n{text}\n")

    def refresh_results(self):
        self.reports = sorted(glob.glob(str(ROOT / "results" / "run_*.md")), reverse=True)
        self.res_list.delete(0, tk.END)
        for p in self.reports:
            self.res_list.insert(tk.END, Path(p).stem.replace("run_", ""))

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
            out.append("일치하는 줄이 없습니다. 비동기 기록이라 1~2초 뒤 다시 검색해 보세요.")
        out.append("읽는 순서: IN(툴→FEP) → INST-REQ(FEP→기관) → INST-RES(기관→FEP) → OUT(FEP→툴). app.log 에서 처리 판단 확인")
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
        self._http_get(f"/ledger/{urllib.request.quote(txn)}", f"원장 {txn}")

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

    # ------------------------------------------------------------------ 종료
    def _on_close(self):
        running = [n for n, p in self.servers.items() if p.alive()]
        if running:
            ans = messagebox.askyesnocancel("종료", f"GUI에서 띄운 서버({', '.join(running)})를 중지할까요?\n"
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
