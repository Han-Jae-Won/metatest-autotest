"""부하 발생기: 지정 TPS로 거래를 보내고 결과를 모두 기록한다 (성능·장애 테스트 공용)."""
import asyncio
import random
import time

from .config import interface_conf
from .transport import make_client
from .txn import fill_fields


class LoadRun:
    def __init__(self, cfg, mix, concurrency=None):
        """mix: [{if_id, data(요청 필드), weight}]"""
        self.cfg = cfg
        from .config import http_missing
        mix = mix or [{"if_id": "default", "data": {}, "weight": 1}]
        self.blocked = sorted({m.get("if_id", "default") for m in mix if http_missing(cfg, m.get("if_id", "default"))})
        self.mix = [m for m in mix if m.get("if_id", "default") not in self.blocked]
        if not self.mix:
            raise RuntimeError(f"실행 불가: 거래 구성의 인터페이스({', '.join(self.blocked)})에 엔드포인트·HTTP 메서드가 없습니다")
        self.weights = [float(m.get("weight", 1)) for m in self.mix]
        self.concurrency = concurrency or int(cfg.get("load", {}).get("concurrency", 50))
        self.results = []          # (if_id, fields, Result)
        self.tps = 0.0
        self._stop = False
        self._q = None

    def set_tps(self, tps):
        self.tps = max(0.0, float(tps))

    def stop(self):
        self._stop = True

    async def _worker(self):
        clients = {}
        try:
            while True:
                item = await self._q.get()
                if item is None:
                    return
                m = item
                if_id = m.get("if_id", "default")
                if if_id not in clients:
                    clients[if_id] = make_client(interface_conf(self.cfg, if_id), self.cfg["layouts"])
                fields = fill_fields(self.cfg, if_id, dict(m.get("data", {})))
                res = await clients[if_id].send(fields)
                res.expect = m.get("expect")
                self.results.append((if_id, fields, res))
        finally:
            for c in clients.values():
                await c.close()

    async def run(self, duration_sec=None):
        """duration_sec 동안(또는 stop() 전까지) 현재 tps로 요청을 넣는다."""
        self._q = asyncio.Queue(maxsize=self.concurrency * 4)
        workers = [asyncio.create_task(self._worker()) for _ in range(self.concurrency)]
        start = time.perf_counter()
        nxt = start
        try:
            while not self._stop:
                now = time.perf_counter()
                if duration_sec is not None and now - start >= duration_sec:
                    break
                if self.tps <= 0:
                    await asyncio.sleep(0.05)
                    nxt = time.perf_counter()
                    continue
                if now < nxt:
                    await asyncio.sleep(min(nxt - now, 0.02))
                    continue
                if nxt < now - 1:   # 1초 넘게 밀리면 따라잡지 않는다
                    nxt = now
                while nxt <= now:   # 이번 틱에 보낼 몫을 한꺼번에 넣는다
                    if not self._q.full():
                        # 대상이 못 따라오면 넣지 않고 넘김(측정 TPS가 목표보다 낮게 나타남)
                        self._q.put_nowait(random.choices(self.mix, self.weights)[0])
                    nxt += 1.0 / self.tps
                await asyncio.sleep(0)
        finally:
            for _ in workers:
                await self._q.put(None)
            await asyncio.gather(*workers, return_exceptions=True)
        return time.perf_counter() - start


def summarize(results, code_field, success_codes, since=None, until=None):
    sel = [x for x in results if (since is None or x[2].sent_at >= since) and (until is None or x[2].sent_at < until)]
    n = len(sel)
    def good(r):
        exp = getattr(r, "expect", None)
        codes = [str(c) for c in exp] if isinstance(exp, list) else ([str(exp)] if exp else success_codes)
        return r.status == "OK" and r.fields.get(code_field) in codes
    ok = [x[2] for x in sel if good(x[2])]
    lat = sorted(r.elapsed_ms for r in ok)
    span = (max(x[2].sent_at for x in sel) - min(x[2].sent_at for x in sel)) if n > 1 else 0
    return {
        "count": n,
        "ok": len(ok),
        "tps": (len(ok) / span) if span > 0 else float(len(ok)),
        "avg_ms": (sum(lat) / len(lat)) if lat else None,
        "p95_ms": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else None,
        "error_rate": ((n - len(ok)) / n) if n else None,
    }
