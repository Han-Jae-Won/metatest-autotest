"""인터페이스목록 시트 + 설정 파일로 JMeter(.jmx)와 k6(.js) 부하 시나리오를 만든다.

- 대상: 인터페이스목록에서 연계 방식이 '동기'이고 확인 상태가 '제외'가 아닌 인터페이스
  (비동기·배치는 요청-응답 부하 도구에 맞지 않아 뺀다. --modes 로 바꿀 수 있다)
- 요청 필드: 테스트케이스 시트에서 그 인터페이스의 '정상' 케이스 요청 데이터, 없으면 loadgen.default_data
- 목표 TPS·응답 기준: 성능테스트 시트 기준값 (없으면 설정 파일)

JMeter
  load.jmx            인터페이스 혼합 부하. TCP(고정길이 전문)는 JSR223(Groovy) 샘플러, HTTP는 HTTP 샘플러
                      실행: jmeter -n -t load.jmx -Jtps=200 -Jthreads=100 -Jduration=600 -l load.jtl -e -o report
  burst_<IF>.jmx      같은 거래번호 N건 동시 발사 (Synchronizing Timer). 승인이 2건 이상이면 마지막 샘플이 실패
k6 (HTTP 인터페이스만. k6 기본 기능은 TCP 소켓을 못 다룸 → TCP는 JMeter 사용)
  load_k6.js          SCENARIO=mix|ramp|burst  k6 run -e SCENARIO=mix -e TPS=200 -e DURATION=10m load_k6.js
"""
import json
import os
import re
from xml.sax.saxutils import escape

from . import excel_io as X
from .config import interface_conf
from . import layout as L


def _num(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def normal_data(book, with_expect=False):
    """인터페이스마다 첫 '정상' 케이스의 요청 데이터 (부하용 기본 거래). with_expect면 (데이터, 기대 응답코드 목록)."""
    normal = {}
    if book.has_sheet(X.SHEET_CASES):
        c = book.table(X.SHEET_CASES, "TC ID")
        for r in c.rows():
            iid, req = str(c.get(r, "인터페이스 ID", "")), c.get(r, "요청 데이터")
            if req and c.get(r, "시나리오 유형") == "정상" and iid not in normal:
                try:
                    d = json.loads(str(req))
                    if isinstance(d, dict) and not d.get("_mode"):
                        exp = [x.strip() for x in str(c.get(r, "기대 응답코드", "") or "").split("|") if x.strip()]
                        normal[iid] = ({k: v for k, v in d.items() if not k.startswith("_")}, exp)
                except json.JSONDecodeError:
                    pass
    return normal if with_expect else {k: v[0] for k, v in normal.items()}


def parse_targets(text):
    """'IF-FEP-001 70, IF-EAI-003 30' / 'IF-FEP-001:70' / 'IF-FEP-001' → [(ID, 비율)] (비율 없으면 1)."""
    out = []
    for part in re.split(r"[,;\n]+", str(text or "")):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\S+?)\s*(?:[:=]|\s)\s*(\d+(?:\.\d+)?)\s*%?$", part)
        out.append((m.group(1), float(m.group(2))) if m else (part.split()[0], 1.0))
    return [(i, w) for i, w in out if w > 0]


def is_single(text):
    return "1개" in str(text or "") or "단일" in str(text or "")


def collect(cfg, book, modes=("동기",)):
    t = book.table(X.SHEET_IFS, "인터페이스 ID")
    normal = normal_data(book)
    out = []
    default_data = cfg.get("loadgen", {}).get("default_data", {"amount": 10000})
    for r in t.rows():
        iid = str(t.get(r, "인터페이스 ID", "")).strip()
        if not iid or iid.startswith("["):
            continue
        if modes and str(t.get(r, "연계 방식", "동기")) not in modes:
            continue
        if str(t.get(r, "확인 상태", "")) == "제외":
            continue
        conf = interface_conf(cfg, iid)
        from .config import http_missing
        why = http_missing(cfg, iid, conf)
        if why:                                   # 엔드포인트·방식 없는 HTTP 인터페이스는 스크립트에서 뺀다
            print(f"  {why} → 부하 스크립트에서 뺌")
            continue
        out.append({"id": iid, "name": str(t.get(r, "인터페이스명", "")), "kind": str(t.get(r, "구분", "")),
                    "conf": conf, "data": normal.get(iid, default_data)})
    crit = {"tps": cfg.get("performance", {}).get("target_tps", 100), "p95": 1000, "avg": 300, "err": 0.001}
    if book.has_sheet(X.SHEET_PERF):
        pt = book.table(X.SHEET_PERF, "시나리오 ID")
        inp = book.inputs(X.SHEET_PERF, pt.header_row)
        crit = {"tps": _num(X.find_input(inp, "목표", "TPS"), crit["tps"]),
                "p95": _num(X.find_input(inp, "95%"), 1000), "avg": _num(X.find_input(inp, "평균"), 300),
                "err": _num(X.find_input(inp, "오류율"), 0.001)}
    return out, crit


# ------------------------------------------------------------------ JMeter
GROOVY_TCP = r'''
import groovy.json.JsonSlurper
def C = new JsonSlurper().parseText(CFG_JSON)
def enc = C.encoding
def f = [:]; f.putAll(C.fields)
def tidLen = C.txn_id_length as int
if (C.burst) {
    f[C.txn_id_field] = props.get('BURST_TXN')
} else if (!f[C.txn_id_field] || f[C.txn_id_field] == '{AUTO}') {
    long r = Math.abs(java.util.concurrent.ThreadLocalRandom.current().nextLong()) % 10000000L
    f[C.txn_id_field] = String.format('%013d%07d', System.currentTimeMillis(), r).take(tidLen).padRight(tidLen, '0')
}
if (C.if_id_field && !f[C.if_id_field]) f[C.if_id_field] = C.if_id
if (C.msg_type_field && !f[C.msg_type_field]) f[C.msg_type_field] = C.msg_type
def bos = new ByteArrayOutputStream()
C.layout.each { fd ->
    int n = fd.length as int
    String v = (f[fd.name] ?: fd['default'] ?: '').toString()
    byte[] b
    if ((fd.type ?: 'AN').toUpperCase() == 'N') b = v.padLeft(n, '0').getBytes(enc)
    else { b = v.getBytes(enc); if (b.length < n) b = (v + ' ' * (n - b.length)).getBytes(enc) }
    bos.write(b, 0, Math.min(b.length, n))
}
byte[] body = bos.toByteArray()
int hl = C.length_header as int
byte[] hdr = hl > 0 ? String.format('%0' + hl + 'd', body.length).getBytes('US-ASCII') : new byte[0]
String key = 'SOCK_' + C.host + ':' + C.port
def sock = C.burst ? null : vars.getObject(key)
try {
    if (sock == null || sock.isClosed()) {
        sock = new Socket(); sock.connect(new InetSocketAddress(C.host as String, C.port as int), C.timeout_ms as int)
        sock.setSoTimeout(C.timeout_ms as int); sock.setTcpNoDelay(true)
        if (!C.burst) vars.putObject(key, sock)
    }
    SampleResult.setSamplerData(new String(hdr, 'US-ASCII') + new String(body, enc))
    def out = sock.getOutputStream(); out.write(hdr); out.write(body); out.flush()
    def din = new DataInputStream(sock.getInputStream())
    int rn = C.resp_length as int
    if (hl > 0) { byte[] h = new byte[hl]; din.readFully(h); rn = Integer.parseInt(new String(h, 'US-ASCII').trim()) }
    byte[] resp = new byte[rn]; din.readFully(resp)
    if (C.burst) sock.close()
    String code = new String(resp, C.code_offset as int, C.code_length as int, enc).trim()
    SampleResult.setResponseData(new String(resp, enc), enc)
    SampleResult.setResponseCode(code)
    boolean ok = (C.expect as List).contains(code)
    if (C.burst) {
        synchronized (props) {
            String k = ok ? 'BURST_OK_CNT' : ('BURST_' + code)
            props.put(k, ((props.get(k) ?: 0) as int) + 1)
        }
        ok = ok || (C.dup_codes as List).contains(code)
    }
    SampleResult.setSuccessful(ok)
    SampleResult.setResponseMessage(ok ? 'OK' : ('응답코드 ' + code))
} catch (SocketTimeoutException e) {
    try { sock?.close() } catch (ignored) {}; vars.remove(key)
    SampleResult.setSuccessful(false); SampleResult.setResponseCode('TIMEOUT'); SampleResult.setResponseMessage(e.toString())
} catch (Exception e) {
    try { sock?.close() } catch (ignored) {}; vars.remove(key)
    SampleResult.setSuccessful(false); SampleResult.setResponseCode('CONN_ERROR'); SampleResult.setResponseMessage(e.toString())
}
'''


def _p(tag, name, val):
    return f'<{tag} name="{escape(name)}">{escape(str(val))}</{tag}>'


def _s(name, val):
    return _p("stringProp", name, val)


def _code_pos(layout, code_f):
    """응답 전문에서 응답코드의 (위치, 길이). 앞에 가변 반복이 있으면 위치를 알 수 없어 고정 부분까지만 센다."""
    off, ln = 0, 2
    for fd in layout:
        if fd["name"] == code_f:
            return off, int(fd["length"])
        if L.is_list(fd):
            off += L.record_length([fd])
            continue
        off += int(fd["length"])
    return off, ln


def _tcp_cfg(cfg, itf, burst=False):
    c, pf = itf["conf"], cfg.get("protocol_fields", {})
    req = cfg["layouts"][c["request_layout"]]
    res = cfg["layouts"][c.get("response_layout", c["request_layout"])]
    off, code_len = _code_pos(res, pf.get("code_field", "resp_code"))
    return {"if_id": itf["id"], "host": c["host"], "port": int(c["port"]), "encoding": c.get("encoding", "euc-kr"),
            "length_header": int(c.get("length_header", 4)), "timeout_ms": int(float(c.get("timeout_sec", 5)) * 1000),
            "layout": req, "resp_length": L.total_length(res), "code_offset": off, "code_length": code_len,
            "fields": {k: v for k, v in itf["data"].items()}, "txn_id_field": pf.get("txn_id_field", "txn_id"),
            "txn_id_length": int(pf.get("txn_id_length", 20)), "if_id_field": pf.get("if_id_field"),
            "msg_type_field": pf.get("msg_type_field"), "msg_type": pf.get("default_msg_type", "0200"),
            "expect": [str(x) for x in pf.get("success_codes", ["00"])] + [str(x) for x in cfg.get("loadgen", {}).get("also_ok_codes", [])],
            "dup_codes": [str(x) for x in pf.get("duplicate_codes", ["94"])], "burst": burst}


def _jsr223(name, script):
    return ('<JSR223Sampler guiclass="TestBeanGUI" testclass="JSR223Sampler" testname="' + escape(name) + '" enabled="true">'
            + _s("scriptLanguage", "groovy") + _s("parameters", "") + _s("filename", "") + _s("cacheKey", "true")
            + _s("script", script) + '</JSR223Sampler><hashTree/>')


def _sampler(cfg, itf, burst=False):
    c = itf["conf"]
    label = f'{itf["id"]} {itf["name"]}'
    if c.get("protocol", "tcp") == "tcp":
        cj = json.dumps(_tcp_cfg(cfg, itf, burst), ensure_ascii=False).replace("'''", "")
        return _jsr223(label, f"def CFG_JSON = '''{cj}'''\n" + GROOVY_TCP)
    # HTTP (요청·응답 형식: JSON / XML / 전문)
    from urllib.parse import urlparse
    from . import msgformat as MF
    u = urlparse(c["url"])
    pf = cfg.get("protocol_fields", {})
    req_fmt, res_fmt = MF.norm(c.get("request_format"), "json"), MF.norm(c.get("response_format"), "json")
    enc, root = c.get("encoding", "euc-kr"), c.get("xml_root", "message")
    body = {k: (v if isinstance(v, list) else str(v)) for k, v in itf["data"].items()}
    tid = pf.get("txn_id_field", "txn_id")
    tid_expr = "${__P(BURST_TXN)}" if burst else "${__time(yyyyMMddHHmmssSSS)}${__Random(100,999)}"
    ph = "T" * int(pf.get("txn_id_length", 20))          # 자리 표시 → JMeter 함수로 바꿈
    body[tid] = ph
    if pf.get("if_id_field"):
        body.setdefault(pf["if_id_field"], itf["id"])
    if pf.get("msg_type_field"):
        body.setdefault(pf["msg_type_field"], pf.get("default_msg_type", "0200"))
    method = str(c.get("method") or "POST").upper()
    path = u.path or "/"
    lay = cfg["layouts"].get(c.get("request_layout")) or []
    if method in ("GET", "DELETE", "HEAD"):              # 항목을 주소 뒤 ?a=1&b=2 로
        from urllib.parse import urlencode
        q = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v))
             for k, v in (L.fill_counts(lay, body) if lay else body).items()}
        path = path + "?" + ((u.query + "&") if u.query else "") + urlencode(q).replace(ph, tid_expr)
        body_text = ""
    elif req_fmt == "fixed":
        body_text = MF.encode(body, "fixed", lay, enc, strict=False).decode(enc)
    else:
        body_text = MF.encode(body, req_fmt, lay, enc, root).decode("utf-8")
    body_text = body_text.replace(ph, tid_expr)
    code_f = pf.get("code_field", "resp_code")
    ok = [str(x) for x in pf.get("success_codes", ["00"])] + ([str(x) for x in pf.get("duplicate_codes", ["94"])] if burst else [])
    if res_fmt == "xml":
        read_code = f"def code = new groovy.xml.XmlSlurper().parseText(prev.getResponseDataAsString())['{code_f}'].text().trim()\n"
    elif res_fmt == "fixed":
        res_lay = cfg["layouts"][c.get("response_layout", c["request_layout"])]
        off, ln = _code_pos(res_lay, code_f)
        read_code = f"def b = prev.getResponseData()\ndef code = b.length >= {off + ln} ? new String(b, {off}, {ln}, '{enc}').trim() : 'SHORT'\n"
    else:
        read_code = (f"def j = new groovy.json.JsonSlurper().parseText(prev.getResponseDataAsString())\n"
                     f"def code = (j['{code_f}'] ?: '').toString()\n")
    ctype = {"json": "application/json; charset=utf-8", "xml": "application/xml; charset=utf-8", "fixed": f"text/plain; charset={enc}"}[req_fmt]
    accept = MF.CONTENT_TYPES[res_fmt].split(";")[0]
    assertion = (read_code +
                 f"if (!{json.dumps(ok)}.contains(code)) {{ AssertionResult.setFailure(true); AssertionResult.setFailureMessage('응답코드 ' + code) }}\n"
                 + ("if (code == '" + str(pf.get('success_codes', ['00'])[0]) + "') synchronized(props) { props.put('BURST_OK_CNT', ((props.get('BURST_OK_CNT') ?: 0) as int) + 1) }\n" if burst else ""))
    if body_text:
        args = ('<boolProp name="HTTPSampler.postBodyRaw">true</boolProp>'
                '<elementProp name="HTTPsampler.Arguments" elementType="Arguments"><collectionProp name="Arguments.arguments">'
                '<elementProp name="" elementType="HTTPArgument"><boolProp name="HTTPArgument.always_encode">false</boolProp>'
                + _s("Argument.value", body_text) + _s("Argument.metadata", "=")
                + '</elementProp></collectionProp></elementProp>')
    else:                                                # GET·DELETE: 본문 없음 (항목은 path의 ?쿼리)
        args = '<elementProp name="HTTPsampler.Arguments" elementType="Arguments"><collectionProp name="Arguments.arguments"/></elementProp>'
    return ('<HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="' + escape(label) + '" enabled="true">'
            + args
            + _s("HTTPSampler.domain", u.hostname) + _s("HTTPSampler.port", u.port or (443 if u.scheme == "https" else 80))
            + _s("HTTPSampler.protocol", u.scheme) + _s("HTTPSampler.path", path) + _s("HTTPSampler.method", method)
            + _s("HTTPSampler.contentEncoding", enc if req_fmt == "fixed" else "UTF-8")
            + _p("intProp", "HTTPSampler.connect_timeout", int(float(c.get("timeout_sec", 5)) * 1000))
            + _p("intProp", "HTTPSampler.response_timeout", int(float(c.get("timeout_sec", 5)) * 1000))
            + '</HTTPSamplerProxy><hashTree>'
            '<HeaderManager guiclass="HeaderPanel" testclass="HeaderManager" testname="' + MF.label(req_fmt) + ' → ' + MF.label(res_fmt)
            + '" enabled="true"><collectionProp name="HeaderManager.headers">'
            '<elementProp name="" elementType="Header">' + _s("Header.name", "Content-Type") + _s("Header.value", ctype) + '</elementProp>'
            '<elementProp name="" elementType="Header">' + _s("Header.name", "Accept") + _s("Header.value", accept) + '</elementProp>'
            '</collectionProp></HeaderManager><hashTree/>'
            '<JSR223Assertion guiclass="TestBeanGUI" testclass="JSR223Assertion" testname="응답코드 확인" enabled="true">'
            + _s("scriptLanguage", "groovy") + _s("parameters", "") + _s("filename", "") + _s("cacheKey", "true") + _s("script", assertion)
            + '</JSR223Assertion><hashTree/></hashTree>')


def _thread_group(name, threads, ramp, loops, duration=None, kind="ThreadGroup"):
    gui = {"ThreadGroup": "ThreadGroupGui", "SetupThreadGroup": "SetupThreadGroupGui", "PostThreadGroup": "PostThreadGroupGui"}[kind]
    x = (f'<{kind} guiclass="{gui}" testclass="{kind}" testname="{escape(name)}" enabled="true">'
         + _s("ThreadGroup.on_sample_error", "continue")
         + '<elementProp name="ThreadGroup.main_controller" elementType="LoopController" guiclass="LoopControlPanel" testclass="LoopController" enabled="true">'
         + '<boolProp name="LoopController.continue_forever">false</boolProp>' + _s("LoopController.loops", loops) + '</elementProp>'
         + _s("ThreadGroup.num_threads", threads) + _s("ThreadGroup.ramp_time", ramp))
    if duration is not None:
        x += '<boolProp name="ThreadGroup.scheduler">true</boolProp>' + _s("ThreadGroup.duration", duration) + _s("ThreadGroup.delay", "0")
    else:
        x += '<boolProp name="ThreadGroup.scheduler">false</boolProp>' + _s("ThreadGroup.duration", "") + _s("ThreadGroup.delay", "")
    return x + '<boolProp name="ThreadGroup.same_user_on_next_iteration">true</boolProp>' + f'</{kind}>'


def _plan(name, body):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3"><hashTree>'
            f'<TestPlan guiclass="TestPlanGui" testclass="TestPlan" testname="{escape(name)}" enabled="true">'
            '<boolProp name="TestPlan.functional_mode">false</boolProp><boolProp name="TestPlan.serialize_threadgroups">true</boolProp>'
            '<elementProp name="TestPlan.user_defined_variables" elementType="Arguments" guiclass="ArgumentsPanel" testclass="Arguments" enabled="true">'
            '<collectionProp name="Arguments.arguments"/></elementProp></TestPlan><hashTree>' + body + '</hashTree></hashTree></jmeterTestPlan>\n')


def jmeter_load(cfg, itfs, crit):
    tps = int(crit["tps"])
    smp = "".join(_sampler(cfg, i) for i in itfs)
    body = (_thread_group("부하 - 인터페이스 혼합", "${__P(threads,50)}", "${__P(rampup,10)}", "-1", "${__P(duration,600)}") + "<hashTree>"
            + '<ConstantThroughputTimer guiclass="TestBeanGUI" testclass="ConstantThroughputTimer" testname="목표 TPS (-Jtps)" enabled="true">'
            + '<intProp name="calcMode">2</intProp>' + _s("throughput", "${__jexl3(${__P(tps," + str(tps) + ")} * 60)}") + '</ConstantThroughputTimer><hashTree/>'
            + '<SwitchController guiclass="SwitchControlGui" testclass="SwitchController" testname="인터페이스 무작위 선택" enabled="true">'
            + _s("SwitchController.value", "${__Random(0," + str(len(itfs) - 1) + ")}") + '</SwitchController><hashTree>'
            + smp + "</hashTree></hashTree>")
    return _plan(f"메타시스템 인터페이스 혼합 부하 ({len(itfs)}개, 목표 {tps}TPS)", body)


def perf_scenarios(book):
    """성능테스트 시트의 각 시나리오를 JMeter 설정값으로 읽는다."""
    from .performance import is_user_mode, parse_duration
    if not book.has_sheet(X.SHEET_PERF):
        return []
    t = book.table(X.SHEET_PERF, "시나리오 ID")
    g = lambda r, c, d=None: (t.get(r, c, d) if t.has(c) else d)  # noqa: E731
    out = []
    for r in t.rows():
        sid = str(g(r, "시나리오 ID", "") or "").strip()
        if not sid or sid.startswith("["):
            continue
        dur_text = str(g(r, "지속 시간·방법", "") or "")
        try:
            dur = parse_duration(dur_text)
        except Exception:
            dur = 600
        targets = parse_targets(g(r, "보낼 인터페이스 (비율)", ""))
        if targets and is_single(g(r, "보낼 대상", "")):
            targets = targets[:1]
        out.append({"id": sid, "name": str(g(r, "유형", "") or ""), "user": is_user_mode(g(r, "부하 방식", "")), "targets": targets,
                    "level": _num(g(r, "부하 수준 (목표 대비)"), 1.0), "duration": int(dur or 600),
                    "users": int(_num(g(r, "동시 사용자 수"), 10)), "ramp": int(_num(g(r, "다 채우는 시간 (초)"), 0)),
                    "loops": int(_num(g(r, "1명당 보낼 횟수"), 1)), "think": int(_num(g(r, "생각 시간 (ms)"), 0))})
    return out


def jmeter_scenario(cfg, itfs, crit, sc):
    """시나리오 1개 = jmx 1개. 동시 사용자 방식이면 쓰레드 그룹 값(사용자 수·Ramp-up·루프) 그대로,
    초당 건수 방식이면 목표 TPS × 부하 수준으로 처리량을 묶는다. 모든 값은 -J로 바꿀 수 있다."""
    mix_note = ""
    if sc.get("targets"):                           # 화면에서 고른 인터페이스·비율이 있으면 그것만
        by_id = {i["id"]: i for i in itfs}
        pick = [(by_id[i], w) for i, w in sc["targets"] if i in by_id]
        if pick:
            itfs = [p[0] for p in pick]
            tot, acc, cuts = sum(w for _, w in pick), 0.0, []
            for _, w in pick[:-1]:
                acc += w
                cuts.append(acc / tot)
            expr = str(len(pick) - 1)
            for k in range(len(cuts) - 1, -1, -1):
                expr = f"(r<{cuts[k]:.6f}?{k}:{expr})"
            sel = "${__groovy(def r=Math.random(); " + expr + ")}" if len(pick) > 1 else "0"
            mix_note = " / " + " · ".join(f"{p[0]['id']} {p[1] / tot:.0%}" for p in pick)
        else:
            sel = "${__Random(0," + str(len(itfs) - 1) + ")}"
    else:
        sel = "${__Random(0," + str(len(itfs) - 1) + ")}"
    smp = ('<SwitchController guiclass="SwitchControlGui" testclass="SwitchController" testname="인터페이스 선택 (비율대로)" enabled="true">'
           + _s("SwitchController.value", sel) + '</SwitchController><hashTree>'
           + "".join(_sampler(cfg, i) for i in itfs) + "</hashTree>")
    think = ""
    if sc.get("think"):
        think = ('<ConstantTimer guiclass="ConstantTimerGui" testclass="ConstantTimer" testname="생각 시간 (-Jthink, ms)" enabled="true">'
                 + _s("ConstantTimer.delay", "${__P(think," + str(sc["think"]) + ")}") + '</ConstantTimer><hashTree/>')
    if sc["user"]:
        loops = sc["loops"] if sc["loops"] > 0 else -1
        dur = None if loops > 0 else "${__P(duration," + str(sc["duration"]) + ")}"
        name = (f"동시 사용자 {sc['users']}명, {sc['ramp']}초에 다 채움, 1명당 "
                + (f"{loops}회 (총 {sc['users'] * loops}건)" if loops > 0 else f"{sc['duration']}초 동안 계속"))
        body = (_thread_group(name, "${__P(threads," + str(sc["users"]) + ")}", "${__P(rampup," + str(sc["ramp"]) + ")}",
                              "${__P(loops," + str(loops) + ")}", dur) + "<hashTree>" + think + smp + "</hashTree>")
        title = f"{sc['id']} {sc['name']} - 동시 사용자 방식{mix_note}"
    else:
        tps = max(1, round(crit["tps"] * (sc["level"] or 1.0)))
        threads = max(10, tps)
        body = (_thread_group(f"초당 {tps}건, {sc['duration']}초", "${__P(threads," + str(threads) + ")}", "${__P(rampup,10)}", "-1",
                              "${__P(duration," + str(sc["duration"]) + ")}") + "<hashTree>"
                + '<ConstantThroughputTimer guiclass="TestBeanGUI" testclass="ConstantThroughputTimer" testname="초당 보낼 건수 (-Jtps)" enabled="true">'
                + '<intProp name="calcMode">2</intProp>' + _s("throughput", "${__jexl3(${__P(tps," + str(tps) + ")} * 60)}")
                + '</ConstantThroughputTimer><hashTree/>' + think + smp + "</hashTree>")
        title = f"{sc['id']} {sc['name']} - 초당 {tps}건{mix_note}"
    return _plan(title, body)


def scenario_guide(scs, crit, itfs):
    """시나리오마다 JMeter·k6 실행 명령 (초보자용 설명 포함)."""
    have = {i["id"] for i in itfs}
    lines = ["성능 시나리오별 실행 방법 (자동 생성)", "",
             "JMeter: jmeter -n -t scenario_<ID>.jmx -l 결과.jtl -e -o 보고서폴더",
             "k6    : k6 run -e ... load_k6.js   (k6는 HTTP 인터페이스만 보냄. TCP·전문은 JMeter로)", ""]
    for sc in scs:
        tg = [(i, w) for i, w in sc.get("targets") or [] if i in have]
        mix = ",".join(f"{i}:{w:g}" for i, w in tg)
        what = ("보낼 인터페이스: " + ", ".join(f"{i} {w:g}" for i, w in tg)) if tg else "보낼 인터페이스: 전체 (고르게)"
        lines.append(f"[{sc['id']}] {sc['name']}  -  {what}")
        lines.append(f"  JMeter: jmeter -n -t scenario_{re.sub(r'[^0-9A-Za-z_-]', '_', sc['id'])}.jmx -l {sc['id']}.jtl")
        m = f" -e MIX={mix}" if mix else ""
        if sc["user"]:
            lp = f"-e LOOPS={sc['loops']}" if sc["loops"] > 0 else f"-e LOOPS=0 -e DURATION={sc['duration']}s"
            lines.append(f"  k6    : k6 run -e SCENARIO=users -e USERS={sc['users']} -e RAMP={sc['ramp']}s {lp}{m} load_k6.js")
        else:
            tps = max(1, round(crit["tps"] * (sc["level"] or 1.0)))
            lines.append(f"  k6    : k6 run -e SCENARIO=mix -e TPS={tps} -e DURATION={sc['duration']}s{m} load_k6.js")
        lines.append("")
    return "\n".join(lines)


def jmeter_burst(cfg, itf, n):
    pf = cfg.get("protocol_fields", {})
    tl = int(pf.get("txn_id_length", 20))
    setup = ("long r = Math.abs(new Random().nextLong()) % 10000000L\n"
             f"props.put('BURST_TXN', String.format('%013d%07d', System.currentTimeMillis(), r).take({tl}).padRight({tl}, '0'))\n"
             "props.remove('BURST_OK_CNT')\nSampleResult.setResponseData('거래번호 ' + props.get('BURST_TXN'), 'UTF-8')\n")
    check = ("int ok = ((props.get('BURST_OK_CNT') ?: 0) as int)\n"
             "def other = props.findAll { k, v -> k.toString().startsWith('BURST_') && !(k in ['BURST_TXN','BURST_OK_CNT']) }\n"
             f"String msg = '동시 {n}건 중 승인 ' + ok + '건, 그 외 응답 ' + other\n"
             "SampleResult.setResponseData(msg, 'UTF-8'); SampleResult.setResponseMessage(msg)\n"
             "SampleResult.setSuccessful(ok <= 1)\nlog.info(msg)\n")
    body = (_thread_group("준비: 거래번호 생성", "1", "0", "1", kind="SetupThreadGroup") + "<hashTree>" + _jsr223("거래번호 생성", setup) + "</hashTree>"
            + _thread_group(f"동시 발사 {n}건", "${__P(burst," + str(n) + ")}", "0", "1") + "<hashTree>"
            + '<SyncTimer guiclass="TestBeanGUI" testclass="SyncTimer" testname="모두 모이면 동시 발사" enabled="true">'
            + _s("groupSize", "${__P(burst," + str(n) + ")}") + '<longProp name="timeoutInMs">30000</longProp></SyncTimer><hashTree/>'
            + _sampler(cfg, itf, burst=True) + "</hashTree>"
            + _thread_group("판정: 이중 승인 여부", "1", "0", "1", kind="PostThreadGroup") + "<hashTree>" + _jsr223("이중 승인 판정 (승인 1건 이하)", check) + "</hashTree>")
    return _plan(f"동일 거래 동시 발사 - {itf['id']} {n}건", body)


# ------------------------------------------------------------------ k6
K6_TMPL = r'''// 자동 생성: python -m metatest export-k6   (인터페이스목록 시트 기준, HTTP 인터페이스 __N__개)
// 실행 예:
//   k6 run -e SCENARIO=mix   -e TPS=__TPS__ -e DURATION=10m load_k6.js     인터페이스 혼합 일정 부하
//   k6 run -e SCENARIO=ramp  -e TPS=__TPS__ load_k6.js                     목표의 50%→200% 단계 증가
//   k6 run -e SCENARIO=burst -e BURST=50 -e IF=__FIRST__ load_k6.js        같은 거래번호 동시 발사 (승인 1건 이하여야 통과)
//   k6 run -e SCENARIO=users -e USERS=100 -e LOOPS=10 load_k6.js           동시 사용자 100명이 1명당 10번
//   시나리오별 명령은 '시나리오별_실행방법.txt' 참고 (MIX=보낼 인터페이스:비율)
__EXCLUDED__
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const INTERFACES = __INTERFACES__;
const CODE_FIELD = '__CODE__';
const TXN_FIELD = '__TXN__';
const OK = __OK__;
const DUP = __DUP__;
const TPS = Number(__ENV.TPS || __TPS__);
const SCENARIO = __ENV.SCENARIO || 'mix';
const BURST = Number(__ENV.BURST || 30);

// 보낼 인터페이스·비율: -e MIX=IF-EAI-001:70,IF-EAI-003:30  (비우면 모든 인터페이스를 고르게)
const MIX = (__ENV.MIX || '').split(',').map(x => x.trim()).filter(x => x).map(x => {
  const [id, w] = x.split(':'); return { itf: INTERFACES.find(i => i.id === id), w: Number(w || 1) };
}).filter(m => m.itf && m.w > 0);
const MIX_TOTAL = MIX.reduce((a, m) => a + m.w, 0);
function pick() {
  if (!MIX.length) return INTERFACES[Math.floor(Math.random() * INTERFACES.length)];
  let r = Math.random() * MIX_TOTAL;
  for (const m of MIX) { if ((r -= m.w) < 0) return m.itf; }
  return MIX[MIX.length - 1].itf;
}
// 동시 사용자 방식: -e SCENARIO=users -e USERS=100 -e RAMP=10s -e LOOPS=10  (LOOPS=0이면 DURATION 동안 계속)
const USERS = Number(__ENV.USERS || 10);
const LOOPS = Number(__ENV.LOOPS || 0);

const approved = new Counter('burst_approved');
const bizFail = new Counter('biz_fail');

const scenarios = {
  mix: { executor: 'constant-arrival-rate', rate: TPS, timeUnit: '1s', duration: __ENV.DURATION || '10m',
         preAllocatedVUs: Math.max(10, TPS), maxVUs: TPS * 10 },
  ramp: { executor: 'ramping-arrival-rate', startRate: Math.round(TPS * 0.5), timeUnit: '1s',
          preAllocatedVUs: Math.max(10, TPS), maxVUs: TPS * 20,
          stages: [0.75, 1.0, 1.25, 1.5, 1.75, 2.0].flatMap(x => [
            { target: Math.round(TPS * x), duration: __ENV.STEP_RAMP || '30s' },
            { target: Math.round(TPS * x), duration: __ENV.STEP || '10m' }]) },
  burst: { executor: 'per-vu-iterations', vus: BURST, iterations: 1, maxDuration: '1m' },
  users: LOOPS > 0
    ? { executor: 'per-vu-iterations', vus: USERS, iterations: LOOPS, maxDuration: __ENV.MAXDUR || '1h' }
    : { executor: 'ramping-vus', startVUs: 0, stages: [{ duration: __ENV.RAMP || '10s', target: USERS },
                                                       { duration: __ENV.DURATION || '10m', target: USERS }] },
};

export const options = {
  scenarios: { [SCENARIO]: scenarios[SCENARIO] },
  thresholds: SCENARIO === 'burst'
    ? { burst_approved: ['count<=1'] }
    : { http_req_failed: ['rate<__ERR__'], http_req_duration: ['p(95)<__P95__', 'avg<__AVG__'], biz_fail: ['count<1'] },
};

function txn() {
  return (Date.now().toString() + Math.floor(Math.random() * 1e7).toString().padStart(7, '0')).slice(0, 20);
}

export function setup() {
  return { burstTxn: txn() };
}

const esc = v => String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const CT = { json: 'application/json; charset=utf-8', xml: 'application/xml; charset=utf-8' };

function send(itf, txnId) {
  const body = Object.assign({}, itf.data, { [TXN_FIELD]: txnId });
  const text = itf.req === 'xml'
    ? `<${itf.root}>` + Object.entries(body).map(([k, v]) => `<${k}>${esc(v)}</${k}>`).join('') + `</${itf.root}>`
    : JSON.stringify(body);
  const params = { headers: { 'Accept': CT[itf.res].split(';')[0] }, timeout: itf.timeout, tags: { if_id: itf.id } };
  let res;
  if (['GET', 'DELETE', 'HEAD'].includes(itf.method)) {   // 항목을 주소 뒤 ?a=1&b=2 로
    const qs = Object.entries(body).map(([k, v]) => encodeURIComponent(k) + '=' +
      encodeURIComponent(typeof v === 'object' ? JSON.stringify(v) : String(v))).join('&');
    res = http.request(itf.method, itf.url + (itf.url.includes('?') ? '&' : '?') + qs, null, params);
  } else {
    params.headers['Content-Type'] = CT[itf.req];
    res = http.request(itf.method, itf.url, text, params);
  }
  let code = '';
  if (itf.res === 'xml') {
    const m = new RegExp(`<${CODE_FIELD}>\\s*([^<]*?)\\s*</${CODE_FIELD}>`).exec(res.body || '');
    code = m ? m[1] : 'NO_XML';
  } else {
    try { code = String(res.json(CODE_FIELD)); } catch (e) { code = 'NO_JSON'; }
  }
  return { res, code };
}

export default function (data) {
  if (SCENARIO === 'burst') {
    const itf = INTERFACES.find(i => i.id === __ENV.IF) || INTERFACES[0];
    const { code } = send(itf, data.burstTxn);
    if (OK.includes(code)) approved.add(1);
    check(code, { '승인 또는 중복 거절': c => OK.includes(c) || DUP.includes(c) });
    return;
  }
  const itf = pick();
  const { res, code } = send(itf, txn());
  const ok = check(res, { [`${itf.id} 응답코드 정상`]: () => OK.includes(code) });
  if (!ok) bizFail.add(1, { if_id: itf.id });
}
'''


def k6_script(cfg, itfs, crit):
    from . import msgformat as MF
    pf = cfg.get("protocol_fields", {})

    def fmts(i):
        return MF.norm(i["conf"].get("request_format"), "json"), MF.norm(i["conf"].get("response_format"), "json")
    http_itfs = [i for i in itfs if i["conf"].get("protocol", "tcp") == "http" and "fixed" not in fmts(i)]
    tcp = [i["id"] for i in itfs if i not in http_itfs]
    excluded = ""
    if tcp:
        excluded = (f"// TCP 또는 고정길이 전문(EUC-KR) 인터페이스 {len(tcp)}개는 k6 기본 기능으로 보낼 수 없어 뺐습니다 → load.jmx(JMeter)로 수행하세요.\n"
                    "// " + ", ".join(tcp[:40]) + (" ..." if len(tcp) > 40 else ""))
    data = [{"id": i["id"], "name": i["name"], "url": i["conf"]["url"], "method": str(i["conf"].get("method") or "POST").upper(), "timeout": f'{float(i["conf"].get("timeout_sec", 5)):g}s',
             "req": fmts(i)[0], "res": fmts(i)[1], "root": i["conf"].get("xml_root", "message"),
             "data": i["data"]} for i in http_itfs]
    rep = {"__N__": str(len(data)), "__TPS__": str(int(crit["tps"])), "__FIRST__": data[0]["id"] if data else "IF-ID",
           "__EXCLUDED__": excluded, "__INTERFACES__": json.dumps(data, ensure_ascii=False, indent=1),
           "__CODE__": pf.get("code_field", "resp_code"), "__TXN__": pf.get("txn_id_field", "txn_id"),
           "__OK__": json.dumps([str(x) for x in pf.get("success_codes", ["00"])]),
           "__DUP__": json.dumps([str(x) for x in pf.get("duplicate_codes", ["94"])]),
           "__ERR__": f'{crit["err"]:g}', "__P95__": f'{crit["p95"]:g}', "__AVG__": f'{crit["avg"]:g}'}
    s = K6_TMPL
    for k, v in rep.items():
        s = s.replace(k, v)
    return s, len(data), len(tcp)


def export(cfg, book, out_dir, what=("jmeter", "k6"), burst_if=None, burst_n=30, modes=("동기",), log=print):
    itfs, crit = collect(cfg, book, modes)
    skip = [i for i in itfs if i["conf"].get("protocol", "tcp") == "tcp" and L.has_list(cfg["layouts"].get(i["conf"].get("request_layout")) or [])]
    if skip:
        log(f"  TCP 다건 요청 인터페이스 {len(skip)}개는 부하 스크립트에서 뺐습니다 (도구의 performance로 수행): " + ", ".join(i["id"] for i in skip))
        itfs = [i for i in itfs if i not in skip]
    if not itfs:
        raise SystemExit("인터페이스목록에 대상(동기) 인터페이스가 없습니다")
    os.makedirs(out_dir, exist_ok=True)
    files = []
    if "jmeter" in what:
        p = os.path.join(out_dir, "load.jmx")
        open(p, "w", encoding="utf-8").write(jmeter_load(cfg, itfs, crit))
        files.append(p)
        targets = [i for i in itfs if i["id"] == burst_if] if burst_if else itfs[:1]
        for itf in targets:
            p = os.path.join(out_dir, f"burst_{itf['id']}.jmx")
            open(p, "w", encoding="utf-8").write(jmeter_burst(cfg, itf, burst_n))
            files.append(p)
        scs = perf_scenarios(book)
        for sc in scs:
            p = os.path.join(out_dir, f"scenario_{re.sub(r'[^0-9A-Za-z_-]', '_', sc['id'])}.jmx")
            open(p, "w", encoding="utf-8").write(jmeter_scenario(cfg, itfs, crit, sc))
            files.append(p)
        if scs:
            p = os.path.join(out_dir, "시나리오별_실행방법.txt")
            open(p, "w", encoding="utf-8").write(scenario_guide(scs, crit, itfs))
            files.append(p)
            log(f"  성능 시나리오별 스크립트 {len(scs)}개 (동시 사용자 방식 {sum(x['user'] for x in scs)}개, "
                f"초당 건수 방식 {sum(not x['user'] for x in scs)}개)")
        log(f"  JMeter: 인터페이스 {len(itfs)}개 (TCP {sum(i['conf'].get('protocol','tcp')=='tcp' for i in itfs)}, "
            f"HTTP {sum(i['conf'].get('protocol')=='http' for i in itfs)}), 목표 {crit['tps']:g}TPS")
    if "k6" in what:
        s, nh, nt = k6_script(cfg, itfs, crit)
        p = os.path.join(out_dir, "load_k6.js")
        open(p, "w", encoding="utf-8").write(s)
        files.append(p)
        log(f"  k6: HTTP 인터페이스 {nh}개" + (f" (TCP·전문 {nt}개는 JMeter로)" if nt else ""))
    for f in files:
        log(f"  생성: {f}")
    return files
