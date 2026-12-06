"""전문 송수신 (TCP 길이헤더+고정길이 전문, HTTP JSON)."""
import asyncio
import time
import urllib.request
import urllib.error

from . import layout as L
from . import msgformat as MF


class Result:
    __slots__ = ("status", "fields", "elapsed_ms", "detail", "sent_at", "expect")

    def __init__(self, status, fields=None, elapsed_ms=0.0, detail="", sent_at=0.0):
        self.status = status          # OK | TIMEOUT | CONN_ERROR | BUILD_ERROR(전문 못 만듦) | PARSE_ERROR(응답 형식 다름)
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
        self.req_fmt = MF.norm(conf.get("request_format"), "fixed")
        self.res_fmt = MF.norm(conf.get("response_format"), "fixed")
        self.root = conf.get("xml_root", "message")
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
            body = raw_body if raw_body is not None else MF.encode(fields, self.req_fmt, self.req_layout, self.enc, self.root)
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
            try:
                res = MF.decode(data, self.res_fmt, self.res_layout, self.enc)
            except Exception as e:
                return Result("PARSE_ERROR", elapsed_ms=el, sent_at=sent_at,
                              detail=f"응답을 {MF.label(self.res_fmt)} 형식으로 읽지 못함: {e} | 받은 내용: {data[:200]!r}")
            return Result("OK", res, el, sent_at=sent_at)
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
        layouts = layouts or {}
        self.url = conf["url"]
        self.timeout = float(conf.get("timeout_sec", 5))
        self.enc = conf.get("encoding", "euc-kr")
        self.req_fmt = MF.norm(conf.get("request_format"), "json")
        self.res_fmt = MF.norm(conf.get("response_format"), "json")
        self.root = conf.get("xml_root", "message")
        self.req_layout = layouts.get(conf.get("request_layout")) or []
        self.res_layout = layouts.get(conf.get("response_layout", conf.get("request_layout"))) or self.req_layout
        ct = MF.CONTENT_TYPES[self.req_fmt]
        if self.req_fmt == "fixed":
            ct = f"text/plain; charset={self.enc}"
        self.headers = {"Content-Type": ct, "Accept": MF.CONTENT_TYPES[self.res_fmt].split(";")[0]}
        self.headers.update(conf.get("headers", {}))

    async def close(self):
        pass

    def _post(self, body):
        req = urllib.request.Request(self.url, body, self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read()

    async def send(self, fields, raw_body=None, gate=None):
        try:
            body = raw_body if raw_body is not None else MF.encode(fields, self.req_fmt, self.req_layout, self.enc, self.root)
        except L.LayoutError as e:
            return Result("BUILD_ERROR", detail=str(e), sent_at=time.time())
        if gate is not None:
            await gate.wait()
        sent_at = time.time()
        t0 = time.perf_counter()
        try:
            data = await asyncio.to_thread(self._post, body)
            el = (time.perf_counter() - t0) * 1000
            try:
                res = MF.decode(data, self.res_fmt, self.res_layout, self.enc)
            except Exception as e:
                return Result("PARSE_ERROR", elapsed_ms=el, sent_at=sent_at,
                              detail=f"응답을 {MF.label(self.res_fmt)} 형식으로 읽지 못함: {e} | 받은 내용: {data[:200]!r}")
            return Result("OK", res, el, sent_at=sent_at)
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
