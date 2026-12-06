"""동일 거래 동시 발사: 같은 거래고유번호의 전문 N건을 연결마다 준비해 두고 한순간에 보낸다.

이중 승인(같은 거래가 두 번 처리되는 결함)을 찾기 위한 기능이다.
판정: 승인 응답 1건, 나머지는 중복 거절(또는 무응답 없이 거절)이고,
DB 설정이 있으면 원장에도 그 거래고유번호가 1건만 있어야 '이중 처리 없음'이다.

사용:
  python -m metatest burst -c config.yaml --if IF-FEP-001 -n 50 --data "{\"amount\": 10000}"
  테스트케이스 시트: 요청 데이터 {"amount": 10000, "_mode": "burst", "_count": 30}, 기대 응답코드 BURST_OK
"""
import asyncio
import time

from .config import interface_conf
from .transport import make_client, Result
from .txn import fill_fields


async def fire(cfg, if_id, data, n=20, log=print):
    pf = cfg.get("protocol_fields", {})
    code_f = pf.get("code_field", "resp_code")
    succ = [str(x) for x in pf.get("success_codes", ["00"])]
    dup = [str(x) for x in pf.get("duplicate_codes", ["94"])]
    from .config import http_missing
    why = http_missing(cfg, if_id)
    if why:
        log(f"  {why}")
        return {"txn_id": "", "sent": 0, "approved": 0, "duplicate_rejected": 0, "no_answer": 0, "spread_ms": 0.0,
                "other": 0, "verdict": "BLOCKED", "summary": why}
    fields = fill_fields(cfg, if_id, {k: v for k, v in data.items() if not k.startswith("_")})
    conf = interface_conf(cfg, if_id)
    clients = [make_client(conf, cfg["layouts"]) for _ in range(n)]
    gate = asyncio.Event()
    try:
        if conf.get("protocol", "tcp") == "tcp":   # 연결을 모두 맺어 둔다
            await asyncio.gather(*(c._conn() for c in clients), return_exceptions=True)
        tasks = [asyncio.create_task(c.send(dict(fields), gate=gate)) for c in clients]
        await asyncio.sleep(0.1)                     # 모두 출발선(gate)에 서게 한다
        t0 = time.perf_counter()
        gate.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        spread_ms = (time.perf_counter() - t0) * 1000
    finally:
        for c in clients:
            await c.close()
    codes = []
    for r in results:
        codes.append(r.code(code_f) if isinstance(r, Result) else f"ERR:{type(r).__name__}")
    s = {
        "txn_id": fields.get(pf.get("txn_id_field", "txn_id")),
        "sent": n,
        "approved": sum(c in succ for c in codes),
        "duplicate_rejected": sum(c in dup for c in codes),
        "no_answer": sum(c in ("TIMEOUT", "CONN_ERROR") or c.startswith("ERR:") for c in codes),
        "spread_ms": round(spread_ms, 1),
    }
    s["other"] = n - s["approved"] - s["duplicate_rejected"] - s["no_answer"]
    from .db import server_view                  # 인터페이스의 '대상 서버' 원장을 본다
    db = server_view(cfg, [if_id]).get("failover", {}).get("db")
    if db:
        from .failover import query_ledger
        try:
            s["ledger_rows"] = len(query_ledger(db, [s["txn_id"]]).get(str(s["txn_id"]).strip(), []))
        except Exception as e:   # 원장 조회 실패는 응답만으로 판정하고 사유를 남긴다
            log(f"  원장 조회 실패(응답만으로 판정): {e}")
    ok = s["approved"] <= 1 and s["no_answer"] == 0 and s.get("ledger_rows", 1) <= 1
    s["verdict"] = "BURST_OK" if ok else "BURST_DOUBLE"
    s["summary"] = (f"동시 {n}건(같은 거래번호) → 승인 {s['approved']}, 중복 거절 {s['duplicate_rejected']}, "
                    f"기타 {s['other']}, 무응답 {s['no_answer']}"
                    + (f", 원장 {s['ledger_rows']}건" if "ledger_rows" in s else "")
                    + f", 응답 완료까지 {s['spread_ms']:.0f}ms")
    log(f"  {if_id}: {s['summary']} → {'이중 처리 없음' if ok else ('응답 없음 (서버 연결·포트 확인)' if s['no_answer'] == n else '이중 처리 의심')}")
    return s
