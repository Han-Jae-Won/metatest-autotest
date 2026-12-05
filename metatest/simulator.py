"""모의 대외기관(겸 FEP) 서버. 실제 기관 없이 툴 전체를 돌려볼 때 쓴다.

- 전문: 4자리 길이헤더 + 고정길이 본문 (설정 파일의 레이아웃)
- 거래 원장: SQLite 파일 (ledger 테이블) → 4단계 대사에 쓰인다
- test_flag 필드:  E1=오류 응답(51), TO=처리하고 응답 안 함, TA=처리도 응답도 안 함, DL=2초 지연
- msg_type: 0200 승인, 0201 재전송(원거래 결과 회신), 0420 취소
- 관리 포트(텍스트 한 줄 명령): NORMAL | DOWN | UP | BLACKHOLE | DELAY <ms> | DROPREPLY | BUGDUP(원장 이중 기록) | RACEDUP(동시 요청 이중 승인) | STATUS
"""
import asyncio
import sqlite3
import time

from . import layout as L
from .transport import frame, read_frame


class Sim:
    def __init__(self, cfg):
        m = cfg.get("simulator", {})
        self.host = m.get("host", "127.0.0.1")
        self.port = int(m.get("port", 9100))
        self.admin_port = int(m.get("admin_port", 9101))
        self.layout = cfg["layouts"][m.get("layout", "fep_std")]
        self.enc = cfg["defaults"].get("encoding", "euc-kr")
        self.hlen = int(m.get("length_header", 4))
        self.db = sqlite3.connect(m.get("ledger", "ledger.db"), isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS ledger (txn_id TEXT, msg_type TEXT, amount TEXT, "
                        "status TEXT, resp_code TEXT, created_at REAL)")
        self.db.execute("CREATE INDEX IF NOT EXISTS ix_ledger_txn ON ledger(txn_id)")
        self.mode, self.delay_ms = "NORMAL", 0
        self.server, self.conns = None, set()

    # ---- 거래 처리 ----
    def _find(self, tid):
        return self.db.execute("SELECT status, resp_code FROM ledger WHERE txn_id=? ORDER BY created_at LIMIT 1",
                               (tid,)).fetchone()

    def _insert(self, f, status, code):
        self.db.execute("INSERT INTO ledger VALUES (?,?,?,?,?,?)",
                        (f.get("txn_id"), f.get("msg_type"), f.get("amount"), status, code, time.time()))

    def process(self, f):
        """(응답코드, 응답 메시지) 또는 None(응답 안 함)"""
        mt, tid, flag = f.get("msg_type", "0200"), f.get("txn_id", ""), f.get("test_flag", "")
        if flag == "TA":
            return None
        if mt == "0201":                       # 재전송: 원거래가 있으면 그 결과를 회신
            orig = self._find(tid)
            if orig:
                return orig[1], "재전송 응답"
            mt = "0200"
        if mt == "0420":                       # 취소
            orig = self._find(tid)
            if orig and orig[0] == "APPROVED":
                self.db.execute("UPDATE ledger SET status='CANCELLED' WHERE txn_id=?", (tid,))
                return "00", "취소 완료"
            return "25", "원거래 없음"
        if self._find(tid):                    # 같은 거래고유번호 중복
            return "94", "중복 거래"
        if flag == "E1":
            self._insert(f, "REJECTED", "51")
            return "51", "승인 거절"
        self._insert(f, "APPROVED", "00")
        if self.mode == "BUGDUP":              # 대사 검증용 결함 흉내: 원장에 두 번 기록
            self._insert(f, "APPROVED", "00")
        if flag == "TO":
            return None
        return "00", "정상 승인"

    async def handle(self, reader, writer):
        self.conns.add(writer)
        n = L.total_length(self.layout)
        try:
            while True:
                body = await read_frame(reader, self.hlen, n)
                if self.mode == "BLACKHOLE":
                    continue
                if len(body) != n:
                    f = L.parse(self.layout, body.ljust(n), self.enc)
                    out = ("30", "전문 포맷 오류")
                else:
                    f = L.parse(self.layout, body, self.enc)
                    if f.get("test_flag") == "DL":
                        await asyncio.sleep(2)
                    if self.mode == "RACEDUP" and f.get("msg_type", "0200") == "0200" and not f.get("test_flag"):
                        # 결함 흉내: 중복 확인과 기록 사이에 틈이 있어 동시 요청이 모두 승인된다
                        seen = self._find(f.get("txn_id", ""))
                        await asyncio.sleep(0.02)
                        if seen:
                            out = ("94", "중복 거래")
                        else:
                            self._insert(f, "APPROVED", "00")
                            out = ("00", "정상 승인")
                    else:
                        out = self.process(f)
                if out is None:
                    continue
                if self.delay_ms:
                    await asyncio.sleep(self.delay_ms / 1000)
                if self.mode == "DROPREPLY":   # 처리는 했지만 응답 전에 연결이 끊김
                    writer.close()
                    return
                f["resp_code"], f["resp_msg"] = out
                f["msg_type"] = str(int(f.get("msg_type") or "200") + 10).rjust(4, "0")
                writer.write(frame(L.build(self.layout, f, self.enc, strict=False), self.hlen))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            self.conns.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    # ---- 장애 제어 ----
    async def start(self):
        if self.server is None:
            self.server = await asyncio.start_server(self.handle, self.host, self.port)

    async def stop(self):
        if self.server:
            self.server.close()
            for w in list(self.conns):   # 열린 연결을 먼저 끊어야 wait_closed가 끝난다
                w.close()
            await self.server.wait_closed()
            self.server = None

    async def admin(self, reader, writer):
        line = (await reader.readline()).decode().strip().split()
        cmd = line[0].upper() if line else "STATUS"
        if cmd == "DOWN":
            await self.stop()
        elif cmd in ("UP", "NORMAL"):
            self.mode, self.delay_ms = "NORMAL", 0
            await self.start()
        elif cmd in ("BLACKHOLE", "DROPREPLY", "BUGDUP", "RACEDUP"):
            self.mode = cmd
        elif cmd == "DELAY":
            self.delay_ms = int(line[1]) if len(line) > 1 else 3000
        cnt = self.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
        writer.write(f"OK mode={self.mode} delay={self.delay_ms}ms up={self.server is not None} ledger={cnt}\n".encode())
        await writer.drain()
        writer.close()


async def http_handler(sim, reader, writer):
    """POST /if/<인터페이스ID> 에 JSON 필드를 받으면 같은 규칙으로 처리해 JSON으로 응답 (EAI·k6 시험용)."""
    import json
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        n = next((int(l.split(":", 1)[1]) for l in lines if l.lower().startswith("content-length:")), 0)
        body = json.loads((await reader.readexactly(n)).decode() or "{}") if n else {}
        body = {k: str(v) for k, v in body.items()}
        if sim.server is None or sim.mode == "BLACKHOLE":
            await asyncio.sleep(3600)
        out = sim.process(body)
        if out is None:
            await asyncio.sleep(3600)
        if sim.delay_ms:
            await asyncio.sleep(sim.delay_ms / 1000)
        body["resp_code"], body["resp_msg"] = out
        data = json.dumps(body, ensure_ascii=False).encode()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
                     + f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
        await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()


async def serve(cfg):
    sim = Sim(cfg)
    await sim.start()
    adm = await asyncio.start_server(sim.admin, sim.host, sim.admin_port)
    hp = int(cfg.get("simulator", {}).get("http_port", 9102))
    await asyncio.start_server(lambda r, w: http_handler(sim, r, w), sim.host, hp)
    print(f"모의 서버 시작: 전문 {sim.host}:{sim.port}, HTTP {sim.host}:{hp}, 관리 {sim.host}:{sim.admin_port}")
    async with adm:
        await adm.serve_forever()
