"""2단계: 인터페이스 기능 테스트 자동 수행.

테스트케이스 시트에서 '요청 데이터'가 있는 행을 수행하고 수행 결과, 실제 결과, 수행자, 수행일을 채운다.
실패하면 결함관리대장에 결함을 등록하고, 이미 결함이 있으면 재검증 결과를 남긴다.

'요청 데이터'(JSON)의 제어 키:
  _mode     normal(기본) | duplicate(같은 전문 2회) | retransmit(재전송) | cancel(원거래 후 취소) | malformed(포맷 오류)
  _retries  retransmit 모드의 재전송 횟수 (기본 1)
  _max_ms   응답시간 상한(ms). 넘으면 실패
  _resp_count  응답 반복 항목(다건)의 기대 건수. 다르면 실패. 예) 3, 0
  loose (_mode)  레이아웃 검사(최대 건수·자리수)를 하지 않고 그대로 보냄 (최대 초과 테스트)
  count_mismatch (_mode)  요청 다건의 건수 항목을 실제 행 수 + 1로 일부러 틀리게 보냄 (포맷 오류 기대)
  _method   이 케이스만 HTTP 방식을 바꿔 보냄. 예) "GET" (방식이 틀리면 기대 응답코드 HTTP_405)
  _endpoint 이 케이스만 다른 주소로 보냄. 예) "/api/nothing" (없는 주소면 HTTP_404)
  burst     같은 거래 _count건(기본 20)을 동시에 발사. 기대 응답코드 BURST_OK (이중 처리 없음)
"""
import asyncio
import json

from . import excel_io as X
from .config import interface_conf
from .transport import make_client
from .txn import parse_request, fill_fields, expected_match

COL_REQ, COL_EXP = "요청 데이터", "기대 응답코드"


async def run_case(cfg, if_id, data, log):
    if data.get("_mode") == "burst":
        from .burst import fire
        from .transport import Result
        b = await fire(cfg, if_id, data, int(data.get("_count", 20)), log)
        code_f = cfg.get("protocol_fields", {}).get("code_field", "resp_code")
        res = Result("OK", {code_f: b["verdict"]}, b["spread_ms"], detail=b["summary"])
        return res, [], {"txn_id": b["txn_id"]}
    conf = interface_conf(cfg, if_id)
    if data.get("_method") or data.get("_endpoint"):   # 이 케이스만 다른 HTTP 방식·주소로 (405·404 테스트)
        from .config import apply_endpoint
        conf = dict(conf)
        if data.get("_method"):
            conf["method"] = str(data["_method"]).upper()
        apply_endpoint(conf, data.get("_endpoint"), if_id, cfg.get("_server_info"))
    client = make_client(conf, cfg["layouts"])
    p = cfg.get("protocol_fields", {})
    code_f = p.get("code_field", "resp_code")
    mode = data.get("_mode", "normal")
    fields = fill_fields(cfg, if_id, data)
    trail = []
    try:
        if mode == "loose":                      # 최대 건수 초과 등 레이아웃 검사를 하지 않고 그대로 보냄
            from . import msgformat as MF
            body = MF.encode(fields, client.req_fmt, client.req_layout, client.enc, client.root, strict=False)
            res = await client.send(fields, raw_body=body)
        elif mode == "count_mismatch":
            from . import layout as L
            from . import msgformat as MF
            f2 = L.fill_counts(client.req_layout, fields)
            for fd in client.req_layout:
                if L.is_list(fd) and fd.get("count_field"):
                    f2[fd["count_field"]] = str(len(f2.get(fd["name"]) or []) + int(data.get("_count_diff", 1)))
                    break
            body = MF.encode(f2, client.req_fmt, client.req_layout, client.enc, client.root, strict=False)
            res = await client.send(f2, raw_body=body)
        elif mode == "malformed":
            from . import msgformat as MF
            body = MF.encode(fields, client.req_fmt, client.req_layout, client.enc, client.root, strict=False)
            res = await client.send(fields, raw_body=body[:-int(data.get("_cut", 5))])
        else:
            res = await client.send(fields)
            trail.append(res.code(code_f))
            if mode == "duplicate":
                res = await client.send(fields)
            elif mode == "cancel":
                f2 = dict(fields)
                f2[p.get("msg_type_field", "msg_type")] = data.get("_cancel_msg_type", p.get("cancel_msg_type", "0420"))
                res = await client.send(f2)
            elif mode == "retransmit":
                f2 = dict(fields)
                f2[p.get("msg_type_field", "msg_type")] = p.get("retransmit_msg_type", "0201")
                for _ in range(int(data.get("_retries", 1))):
                    res = await client.send(f2)
                    trail.append("재전송:" + res.code(code_f))
                    if res.status == "OK":
                        break
        return res, trail, fields
    finally:
        await client.close()


def run(cfg, book, only_pending=False, case_filter=None, log=print):
    t = book.table(X.SHEET_CASES, "TC ID")
    if not t.has(COL_REQ):
        t.ensure_col(COL_REQ)
        t.ensure_col(COL_EXP)
        log("  '요청 데이터', '기대 응답코드' 열이 없어 새로 만들었습니다. 케이스별로 채운 뒤 다시 실행하세요")
    defects = book.table(X.SHEET_DEFECTS, "결함 ID") if book.has_sheet(X.SHEET_DEFECTS) else None
    stats = {"성공": 0, "실패": 0, "건너뜀": 0, "실행 불가": 0}
    from .config import http_missing
    records = []
    for r in list(t.rows()):
        tc = str(t.get(r, "TC ID"))
        if case_filter and tc not in case_filter:
            continue
        if only_pending and t.get(r, "수행 결과") == "성공":
            continue
        try:
            data = parse_request(t.get(r, COL_REQ))
        except ValueError as e:
            t.set(r, "실제 결과", f"[자동] {e}")
            stats["건너뜀"] += 1
            continue
        if data is None:
            stats["건너뜀"] += 1
            continue
        expected = t.get(r, COL_EXP) or "|".join(cfg.get("protocol_fields", {}).get("success_codes", ["00"]))
        if_id = str(t.get(r, "인터페이스 ID", "default"))
        why = http_missing(cfg, if_id)
        if why:                                  # 엔드포인트·방식 없는 HTTP 인터페이스: 보내지 않음 (실패·결함 아님)
            t.set(r, "수행 결과", "실행 불가")
            t.set(r, "실제 결과", f"[자동] {why}")
            stats["실행 불가"] += 1
            log(f"  {tc}: {why}")
            continue
        try:
            res, trail, fields = asyncio.run(run_case(cfg, if_id, data, log))
        except Exception as e:  # 설정 오류 등
            t.set(r, "실제 결과", f"[자동] 수행 불가: {e}")
            stats["건너뜀"] += 1
            log(f"  {tc}: 수행 불가 - {e}")
            continue
        code = res.code(cfg.get("protocol_fields", {}).get("code_field", "resp_code"))
        ok = expected_match(expected, code)
        if ok and data.get("_max_ms") and res.elapsed_ms > float(data["_max_ms"]):
            ok = False
        actual = f"응답코드 {code}, {res.elapsed_ms:.0f}ms"
        lists = {k: v for k, v in res.fields.items() if isinstance(v, list)}
        if lists:
            actual += ", 응답 " + ", ".join(f"{k} {len(v)}건" for k, v in lists.items())
        if "_resp_count" in data and res.status == "OK":
            got = len(next(iter(lists.values()))) if lists else 0
            if got != int(data["_resp_count"]):
                ok = False
                actual += f" (기대 {data['_resp_count']}건)"
        if len(trail) > 1 or (trail and data.get("_mode") not in (None, "normal")):
            actual += f" (경과: {' → '.join(trail)} → {code})"
        if res.detail:
            actual += f", {res.detail}"
        verdict = "성공" if ok else "실패"
        t.set(r, "수행 결과", verdict)
        t.set(r, "실제 결과", actual)
        t.set(r, "수행자", cfg["tester"])
        t.set(r, "수행일", X.today())
        stats[verdict] += 1
        log(f"  {tc}: {verdict} (기대 {expected}, 실제 {code}, {res.elapsed_ms:.0f}ms)")
        if defects is not None:
            _defect(cfg, t, r, tc, defects, ok, expected, actual, data)
        records.append({"tc": tc, "verdict": verdict, "expected": str(expected), "actual": actual,
                        "request": {k: v for k, v in fields.items()}})
    return stats, records


def _defect(cfg, t, r, tc, d, ok, expected, actual, data):
    did = t.get(r, "결함 ID")
    row = None
    if did:
        row = next((x for x in d.rows() if str(d.get(x, "결함 ID")) == str(did)), None)
    if row is not None:
        # 이미 등록된 결함: 재검증 결과를 남긴다
        state = d.get(row, "상태")
        if state in ("수정완료", "재검증중", "재오픈") or not ok:
            d.set(row, "재검증 결과", "통과" if ok else "실패")
            d.set(row, "재검증일", X.today())
            d.set(row, "상태", "종료" if ok else "재오픈")
        return
    if ok or not cfg.get("auto_defect", True):
        return
    n = sum(1 for _ in d.rows()) + 1
    new_id = f"DEF-{X.today():%Y%m%d}-{n:03d}"
    nr = d.last_row() + 1
    d.set(nr, "결함 ID", new_id)
    d.set(nr, "TC ID", tc)
    d.set(nr, "상태", "등록")
    d.set(nr, "결함 내용", f"[자동] 기대 응답 {expected}, 실제 {actual}")
    d.set(nr, "재현 절차·로그", "요청 데이터: " + json.dumps(data, ensure_ascii=False))
    d.set(nr, "등록자", cfg["tester"])
    d.set(nr, "등록일", X.today())
    t.set(r, "결함 ID", new_id)
