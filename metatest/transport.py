"""전문 송수신 (TCP 길이헤더+고정길이 전문, HTTP JSON)."""
import asyncio
import json
import time
import urllib.request
import urllib.error

from . import layout as L


class Result:
    __slots__ = ("status", "fields", "elapsed_ms", "detail", "sent_at", "expect")

    def __init__(self, status, fields=None, elapsed_ms=0.0, detail="", sent_at=0.0):
        self.status = status          # OK | TIMEOUT | CONN_ERROR | BUILD_ERROR
        self.fields = fields or {}
        self.elapsed_ms = elapsed_ms
        self.detail = detail
        self.sent_at = sent_at
        self.expect = None

    def code(self, code_field):
        if self.status != "OK":
            return self.status
        return self.fields.get(code_field, "")


def frame(body, header_len):
    if not header_len:
        return body
    return str(len(body)).rjust(header_len, "0").encode("ascii") + body


async def read_frame(reader, header_len, fixed_len=None):
    if header_len:
        hdr = await reader.readexactly(header_len)
        n = int(hdr.decode("ascii"))
    else:
        n = fixed_len
    return await reader.readexactly(n)


class TcpClient:
    """연결을 재사용하는 TCP 클라이언트. 한 연결에 요청 1건씩 순차 처리."""

    def __init__(self, conf, layouts):
        self.host, self.port = conf["host"], int(conf["port"])
        self.timeout = float(conf.get("timeout_sec", 5))
        self.enc = conf.get("encoding", "euc-kr")
        self.hlen = int(conf.get("length_header", 4))
        self.req_layout = layouts[conf["request_layout"]]
        self.res_layout = layouts[conf.get("response_layout", conf["request_layout"])]
        self.keep = conf.get("keep_alive", True)
        self._rw = None

    async def _conn(self):
        if self._rw is None:
            self._rw = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout)
        return self._rw

    async def close(self):
        if self._rw:
            try:
                self._rw[1].close()
                await self._rw[1].wait_closed()
            except Exception:
                pass
            self._rw = None

    async def send(self, fields, raw_body=None, gate=None):
        """gate(asyncio.Event)를 주면 연결·전문 준비까지 마친 뒤 gate가 열릴 때 동시에 보낸다."""
        sent_at = time.time()
        t0 = time.perf_counter()
        try:
            body = raw_body if raw_body is not None else L.build(self.req_layout, fields, self.enc)
        except L.LayoutError as e:
            return Result("BUILD_ERROR", detail=str(e), sent_at=sent_at)
        try:
            reader, writer = await self._conn()
            if gate is not None:
                await gate.wait()
                sent_at, t0 = time.time(), time.perf_counter()
            writer.write(frame(body, self.hlen))
            await writer.drain()
            data = await asyncio.wait_for(
                read_frame(reader, self.hlen, L.total_length(self.res_layout)), self.timeout)
            el = (time.perf_counter() - t0) * 1000
            if not self.keep:
                await self.close()
            return Result("OK", L.parse(self.res_layout, data, self.enc), el, sent_at=sent_at)
        except asyncio.TimeoutError:
            await self.close()
            return Result("TIMEOUT", elapsed_ms=(time.perf_counter() - t0) * 1000,
                          detail=f"{self.timeout}초 무응답", sent_at=sent_at)
        except (OSError, asyncio.IncompleteReadError, ValueError) as e:
            await self.close()
            return Result("CONN_ERROR", elapsed_ms=(time.perf_counter() - t0) * 1000,
                          detail=f"{type(e).__name__}: {e}", sent_at=sent_at)


class HttpClient:
    """요청 필드를 JSON으로 POST하고 응답 JSON을 필드로 받는다."""

    def __init__(self, conf, layouts=None):
        self.url = conf["url"]
        self.timeout = float(conf.get("timeout_sec", 5))
        self.headers = {"Content-Type": "application/json; charset=utf-8"}
        self.headers.update(conf.get("headers", {}))

    async def close(self):
        pass

    def _post(self, fields):
        req = urllib.request.Request(self.url, json.dumps(fields, ensure_ascii=False).encode(),
                                     self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode() or "{}")

    async def send(self, fields, raw_body=None, gate=None):
        if gate is not None:
            await gate.wait()
        sent_at = time.time()
        t0 = time.perf_counter()
        try:
            res = await asyncio.to_thread(self._post, fields)
            return Result("OK", res, (time.perf_counter() - t0) * 1000, sent_at=sent_at)
        except (TimeoutError, urllib.error.URLError) as e:
            st = "TIMEOUT" if "timed out" in str(e) else "CONN_ERROR"
            return Result(st, elapsed_ms=(time.perf_counter() - t0) * 1000, detail=str(e), sent_at=sent_at)


def make_client(conf, layouts):
    proto = conf.get("protocol", "tcp").lower()
    if proto == "tcp":
        return TcpClient(conf, layouts)
    if proto == "http":
        return HttpClient(conf, layouts)
    raise ValueError(f"지원하지 않는 protocol: {proto} (tcp/http). 큐(MQ) 연계는 http 게이트웨이나 별도 어댑터로 연결하세요")
