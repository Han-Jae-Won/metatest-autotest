"""4단계: 장애·복구 테스트 자동 수행과 로그·DB 대사.

흐름 (시나리오마다):
  1. 기준 부하를 건다 (장애복구테스트 시트의 '부하 조건' x 성능테스트 시트의 목표 TPS)
  2. warmup 후 장애 유발(inject hook) → fault_sec 유지 → 복구(recover hook)
  3. 첫 정상 응답 이후 settle 초 더 부하를 준 뒤 멈춘다
  4. 장애 구간 거래 중 응답을 못 받은 거래는 재전송(재조회)으로 상태를 확정한다
  5. 툴의 송신 기록과 DB(거래 원장)를 거래고유번호로 1건씩 맞춰 확정·불명·중복·유실을 센다

설정 파일 failover 항목:
  warmup_sec, settle_sec, load_tps(선택)
  db: {driver: sqlite3, connect: {database: ...}, query: "SELECT txn_id, status FROM ledger WHERE txn_id IN ({ids})",
       final_statuses: [APPROVED, REJECTED, CANCELLED]}
  scenarios: {DR-01: {inject: hook, recover: hook, fault_sec: 20, mix: [...]}}
"""
import asyncio
import importlib
import re
import time

from . import excel_io as X
from .config import interface_conf
from .hooks import run_hook
from .load import LoadRun
from .transport import make_client


def query_ledger(db, txn_ids):
    """거래고유번호별 DB 행 목록 {txn_id: [status, ...]}"""
    mod = importlib.import_module(db.get("driver", "sqlite3"))
    conn = mod.connect(**db.get("connect", {}))
    out = {}
    try:
        cur = conn.cursor()
        ids = list(txn_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = db["query"].replace("{ids}", ",".join("'" + str(x).replace("'", "") + "'" for x in chunk))
            cur.execute(q)
            for tid, st in cur.fetchall():
                out.setdefault(str(tid).strip(), []).append(str(st).strip())
    finally:
        conn.close()
    return out


async def resolve_unknown(cfg, items, log):
    """응답을 못 받은 거래를 재전송해 상태를 확정한다. {txn_id: 최종 코드}"""
    pf = cfg.get("protocol_fields", {})
    rt = pf.get("retransmit_msg_type")
    out = {}
    if not rt or not items:
        return out
    clients = {}
    try:
        for if_id, fields in items:
            if if_id not in clients:
                clients[if_id] = make_client(interface_conf(cfg, if_id), cfg["layouts"])
            f2 = dict(fields)
            f2[pf.get("msg_type_field", "msg_type")] = rt
            res = await clients[if_id].send(f2)
            out[fields[pf["txn_id_field"]]] = res.code(pf.get("code_field", "resp_code"))
    finally:
        for c in clients.values():
            await c.close()
    log(f"    불명 거래 {len(items)}건 재전송 → 응답 {sum(1 for v in out.values() if v not in ('TIMEOUT', 'CONN_ERROR'))}건")
    return out


async def run_scenario(cfg, sc, load_tps, log):
    fc = cfg.get("failover", {})
    pf = cfg.get("protocol_fields", {})
    code_f, succ, tid_f = pf.get("code_field", "resp_code"), pf.get("success_codes", ["00"]), pf["txn_id_field"]
    load = LoadRun(cfg, sc.get("mix") or cfg.get("performance", {}).get("mix"), fc.get("concurrency"))
    if load.blocked:
        log(f"    실행 불가로 거래 구성에서 뺀 인터페이스: {', '.join(load.blocked)} (엔드포인트·HTTP 메서드 미지정)")
    load.set_tps(load_tps)
    t_run = asyncio.create_task(load.run())
    await asyncio.sleep(float(fc.get("warmup_sec", 5)))
    t_inject = time.time()
    await run_hook(sc.get("inject"), log)
    await asyncio.sleep(float(sc.get("fault_sec", fc.get("fault_sec", 20))))
    await run_hook(sc.get("recover"), log)
    t_recover = time.time()
    # 복구 후 첫 정상 응답을 기다린다 (최대 recovery_wait_sec)
    deadline = time.time() + float(fc.get("recovery_wait_sec", 120))
    while time.time() < deadline:
        if any(r.status == "OK" and r.sent_at >= t_recover for _, _, r in load.results):
            break
        await asyncio.sleep(0.2)
    await asyncio.sleep(float(fc.get("settle_sec", 5)))
    load.stop()
    await t_run

    window = [(i, f, r) for i, f, r in load.results if r.sent_at >= t_inject]
    # 절체·복구 시간: 장애 유발 이후 첫 실패부터 그 뒤 첫 정상 응답까지
    fails = sorted(r.sent_at for _, _, r in window if r.status != "OK")
    rec_sec = 0.0
    if fails:
        after = [r.sent_at + r.elapsed_ms / 1000 for _, _, r in window if r.status == "OK" and r.sent_at > fails[0]]
        rec_sec = (min(after) - fails[0]) if after else None
    unknown = [(i, f) for i, f, r in window if r.status != "OK"]
    resolved = await resolve_unknown(cfg, unknown, log)

    G = len(window)
    counts = {"확정": 0, "불명": 0, "중복": 0, "유실": 0}
    db = fc.get("db")
    ledger = query_ledger(db, [f[tid_f] for _, f, _ in window]) if db else None
    finals = set(db.get("final_statuses", [])) if db else set()
    for _, f, r in window:
        tid = f[tid_f]
        code = r.code(code_f) if r.status == "OK" else resolved.get(tid, r.status)
        answered = code not in ("TIMEOUT", "CONN_ERROR")
        if ledger is None:
            counts["확정" if answered else "불명"] += 1
            continue
        rows = ledger.get(tid, [])
        if len(rows) > 1:
            counts["중복"] += 1
        elif len(rows) == 1:
            counts["확정" if (rows[0] in finals and answered) else "불명"] += 1
        else:
            if code in succ:
                counts["유실"] += 1        # 승인 응답을 받았는데 원장에 없음
            elif answered:
                counts["확정"] += 1        # 거절 응답이고 원장에도 없음: 정상적으로 미처리 확정
            else:
                counts["불명"] += 1
    match = ledger is not None and counts["불명"] == counts["중복"] == counts["유실"] == 0
    note = (f"장애 유발 {time.strftime('%H:%M:%S', time.localtime(t_inject))}, "
            f"복구 조치 후 {(t_recover - t_inject):.0f}초 시점, 송신 {len(load.results)}건 중 장애 구간 {G}건, "
            f"재전송 확정 {len(resolved)}건" + ("" if db else ", DB 설정 없음: 툴 기록만으로 집계"))
    return {"G": G, "H": counts["확정"], "I": counts["불명"], "J": counts["중복"], "K": counts["유실"],
            "L": None if rec_sec is None else round(rec_sec, 1),
            "match": ("일치" if match else "불일치") if ledger is not None else None, "note": note}


def run(cfg, book, only=None, log=print):
    t = book.table(X.SHEET_DR, "시나리오 ID")
    inp = book.inputs(X.SHEET_DR, t.header_row)
    fc = cfg.get("failover", {})
    load_tps = fc.get("load_tps")
    if not load_tps:
        target = cfg.get("performance", {}).get("target_tps", 100)
        if book.has_sheet(X.SHEET_PERF):
            pt = book.table(X.SHEET_PERF, "시나리오 ID")
            target = float(X.find_input(book.inputs(X.SHEET_PERF, pt.header_row), "목표", "TPS", default=target))
        cond = str(X.find_input(inp, "부하", default="50%"))
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", cond)
        load_tps = target * (float(m.group(1)) / 100 if m else 0.5)
    scs = fc.get("scenarios", {})
    done = []
    for r in list(t.rows()):
        sid = str(t.get(r, "시나리오 ID"))
        if only and sid not in only:
            continue
        # 장애 유형별 설정(by_type)이 먼저, 없으면 시나리오 ID별 설정
        sc = (fc.get("by_type") or {}).get(str(t.get(r, "장애 유형", "") or "").strip()) or scs.get(sid)
        if not sc:
            log(f"  {sid}: 설정 파일에 장애 유발 방법이 없어 건너뜀 (failover.scenarios의 ID 또는 failover.by_type의 장애 유형으로 추가)")
            continue
        from .db import server_view
        mix = sc.get("mix") or cfg.get("performance", {}).get("mix") or []
        view = server_view(cfg, [m.get("if_id") for m in mix])
        if view is not cfg:                          # 거래가 모두 같은 '대상 서버'로 가면 장애 유발·원장 조회도 그 서버로
            vf = view.get("failover", {})
            sc = (vf.get("by_type") or {}).get(str(t.get(r, "장애 유형", "") or "").strip()) or vf.get("scenarios", {}).get(sid) or sc
        log(f"  {sid}: 부하 {load_tps:.0f}TPS에서 장애 유발" + (f" (대상 서버: {view.get('_server')})" if view is not cfg else ""))
        try:
            res = asyncio.run(run_scenario(view, sc, load_tps, log))
        except RuntimeError as e:                    # 거래 구성이 모두 '실행 불가' (엔드포인트·방식 미지정)
            if "실행 불가" not in str(e):
                raise
            log(f"    {e}")
            t.set(r, "판정", "실행 불가")
            t.set(r, "관찰 내용", f"[자동 {X.today():%Y-%m-%d}] {e}")
            continue
        for col, k in (("장애 시점 거래 수", "G"), ("상태 확정 건수", "H"), ("상태 불명 건수", "I"),
                       ("중복 처리 건수", "J"), ("유실 건수", "K"), ("절체·복구 시간 (초)", "L")):
            t.set(r, col, res[k])
        if res["match"]:
            t.set(r, "대사 결과", res["match"])
        t.set(r, "관찰 내용", f"[자동 {X.today():%Y-%m-%d}] {res['note']}")
        log(f"    → 구간 {res['G']}건: 확정 {res['H']}, 불명 {res['I']}, 중복 {res['J']}, 유실 {res['K']}, "
            f"복구 {res['L']}초, 대사 {res['match'] or '-'}")
        done.append({"id": sid, **res})
    return done
