"""3단계: 성능 테스트 자동 수행.

성능테스트 시트의 기준값(목표 TPS 등)과 시나리오별 부하 수준·지속 시간을 읽어 부하를 주고,
측정 TPS, 평균·95% 응답, 오류율, CPU 최대, 관찰 내용을 채운다. 판정 열은 시트 수식이 계산한다.

설정 파일 performance 항목:
  mix: [{if_id, data, weight}]          거래 구성비 (기본)
  cpu_command: "..."                     CPU 사용률(%)을 숫자 하나로 출력하는 명령 (선택)
  scenarios: {PT-08: {before: hook, during: hook, after: hook, mix: [...]}}
"""
import asyncio
import re
import time

from . import excel_io as X
from .hooks import run_hook, shell_number
from .load import LoadRun, summarize


def parse_duration(text):
    """'30분', '1시간', '[8]시간', '50%에서 10분마다 25%p씩 증가' 등에서 초를 뽑는다."""
    s = str(text or "")
    # 첫 번째 시간 값만 쓴다. 단계형은 그것이 단계 길이, 나머지는 보조 설명(예: 응답 3초 지연)이다
    m = re.search(r"\[?(\d+(?:\.\d+)?)\]?\s*(시간|분|초)", s)
    return float(m.group(1)) * {"시간": 3600, "분": 60, "초": 1}[m.group(2)] if m else 600


def parse_ramp(text):
    """단계 증가형이면 (시작 비율, 단계 증가폭) 반환."""
    s = str(text or "")
    if "증가" not in s and "마다" not in s:
        return None
    start = re.search(r"(\d+)\s*%에서", s)
    step = re.search(r"(\d+)\s*%p", s)
    return (int(start.group(1)) / 100 if start else 0.5, int(step.group(1)) / 100 if step else 0.25)


async def _cpu_sampler(cmd, out, stop):
    while not stop.is_set():
        v = await asyncio.to_thread(shell_number, cmd)
        if v is not None:
            out.append(v)
        try:
            await asyncio.wait_for(stop.wait(), 5)
        except asyncio.TimeoutError:
            pass


def sheet_targets(cfg, book, t, r, log):
    """성능 시나리오 줄의 '보낼 대상'·'보낼 인터페이스 (비율)' → LoadRun mix. 비어 있으면 None (설정 파일 mix 사용)."""
    from .loadgen import normal_data, parse_targets, is_single
    text = t.get(r, "보낼 인터페이스 (비율)", "") if t.has("보낼 인터페이스 (비율)") else ""
    targets = parse_targets(text)
    if not targets:
        return None
    if is_single(t.get(r, "보낼 대상", "") if t.has("보낼 대상") else "") and len(targets) > 1:
        log(f"    '인터페이스 1개만'인데 {len(targets)}개가 적혀 있어 첫 번째({targets[0][0]})만 보냅니다")
        targets = targets[:1]
    normal = normal_data(book, with_expect=True)
    default = cfg.get("loadgen", {}).get("default_data", {"amount": 10000})
    mix, nodata = [], []
    for iid, w in targets:
        data, exp = normal.get(iid, (None, []))
        if data is None:
            nodata.append(iid)
            data = default
        m = {"if_id": iid, "weight": w, "data": dict(data)}
        if exp:
            m["expect"] = exp
        mix.append(m)
    tot = sum(w for _, w in targets)
    log("    보낼 인터페이스: " + ", ".join(f"{i} {w / tot:.0%}" for i, w in targets))
    if nodata:
        log(f"    정상 케이스 요청 데이터가 없어 기본값({default})으로 보냄: {', '.join(nodata)}")
    return mix


USER_MODE = "동시 사용자(JMeter 방식)"
TPS_MODE = "초당 건수(TPS)"


def is_user_mode(text):
    t = str(text or "")
    return "사용자" in t or "JMeter" in t or "쓰레드" in t or "스레드" in t


def user_plan(users, ramp, loops, duration, scale):
    """짧은 실행(scale<1)이면 사용자 수는 그대로, Ramp-up·반복 횟수·지속 시간을 줄인다. (실제 Ramp-up, 실제 반복, 실제 지속)"""
    if scale >= 1:
        return ramp, loops, duration
    return ramp * scale, (max(1, round(loops * scale)) if loops else 0), (duration * scale if duration else None)


async def run_users_scenario(cfg, sc_conf, users, ramp, loops, duration, think_ms, scale, log):
    pc = cfg.get("performance", {})
    pf = cfg.get("protocol_fields", {})
    code_f, succ = pf.get("code_field", "resp_code"), pf.get("success_codes", ["00"])
    load = LoadRun(cfg, sc_conf.get("mix") or pc.get("mix"), pc.get("concurrency"))
    if load.blocked:
        log(f"    실행 불가로 거래 구성에서 뺀 인터페이스: {', '.join(load.blocked)} (엔드포인트·HTTP 메서드 미지정)")
    r_ramp, r_loops, r_dur = user_plan(users, ramp, loops, duration, scale)
    cpu, stop = [], asyncio.Event()
    cpu_task = asyncio.create_task(_cpu_sampler(pc["cpu_command"], cpu, stop)) if pc.get("cpu_command") else None
    await run_hook(sc_conf.get("before"), log)
    try:
        if sc_conf.get("during"):
            t_run = asyncio.create_task(load.run_users(users, r_ramp, r_loops, r_dur if not r_loops else None, think_ms))
            await asyncio.sleep(max(1.0, r_ramp + 1))
            await run_hook(sc_conf.get("during"), log)
            elapsed = await t_run
        else:
            elapsed = await load.run_users(users, r_ramp, r_loops, r_dur if not r_loops else None, think_ms)
    finally:
        await run_hook(sc_conf.get("after"), log)
        stop.set()
        if cpu_task:
            await cpu_task
    s = summarize(load.results, code_f, succ)
    s["cpu_max"] = max(cpu) / 100 if cpu else None
    notes = [f"동시 사용자 {users}명, 다 채우는 시간 {r_ramp:g}초, 1명당 {r_loops or '지속 시간 동안 계속'}"
             + ("회" if r_loops else "") + (f", 생각 시간 {think_ms:g}ms" if think_ms else "")]
    errs = {}
    for _, _, r in load.results:
        c = r.code(code_f)
        exp = r.expect if isinstance(r.expect, list) else ([r.expect] if r.expect else succ)
        if c not in [str(e) for e in exp]:
            errs[c] = errs.get(c, 0) + 1
    if errs:
        notes.append("오류 분포: " + ", ".join(f"{k} {v}건" for k, v in sorted(errs.items(), key=lambda x: -x[1])[:5]))
    notes.append(f"총 {s['count']}건 송신, 실제 수행 {elapsed:.0f}초")
    notes.append(mix_counts(load.results))
    s["elapsed"] = elapsed
    return s, "; ".join(notes)


def mix_counts(results):
    """실제로 보낸 인터페이스별 건수 (비율이 의도대로 나갔는지 확인용)."""
    cnt = {}
    for if_id, _, _ in results:
        cnt[if_id] = cnt.get(if_id, 0) + 1
    tot = sum(cnt.values()) or 1
    return "인터페이스별: " + ", ".join(f"{k} {v}건({v / tot:.0%})" for k, v in sorted(cnt.items(), key=lambda x: -x[1]))


def short_mark(scale, design_sec, real_sec):
    """판정 옆 '실행 구분' 칸: 설계보다 짧게 돌렸으면 그렇게 표시."""
    def fmt(x):
        x = float(x or 0)
        return f"{x / 3600:g}시간" if x >= 3600 and x % 3600 == 0 else (f"{x / 60:g}분" if x >= 60 and x % 60 == 0 else f"{x:.0f}초")
    if scale >= 1:
        return "정식 실행"
    return f"⚡ 짧은 실행 (설계 {fmt(design_sec)} → {fmt(real_sec)}, 판정은 참고용)"


async def run_scenario(cfg, sc_conf, target_tps, level, duration, ramp, limits, scale, log):
    pc = cfg.get("performance", {})
    pf = cfg.get("protocol_fields", {})
    code_f, succ = pf.get("code_field", "resp_code"), pf.get("success_codes", ["00"])
    load = LoadRun(cfg, sc_conf.get("mix") or pc.get("mix"), pc.get("concurrency"))
    if load.blocked:
        log(f"    실행 불가로 거래 구성에서 뺀 인터페이스: {', '.join(load.blocked)} (엔드포인트·HTTP 메서드 미지정)")
    cpu, stop = [], asyncio.Event()
    cpu_task = asyncio.create_task(_cpu_sampler(pc["cpu_command"], cpu, stop)) if pc.get("cpu_command") else None
    await run_hook(sc_conf.get("before"), log)
    notes = []
    try:
        if ramp:
            start_lvl, step = ramp
            step_sec = max(1.0, duration * scale)
            lvl, threshold, peak, nsteps = start_lvl, None, 0.0, 0
            t_run = asyncio.create_task(load.run())
            while lvl <= level + 1e-9:
                load.set_tps(target_tps * lvl)
                t0 = time.time()
                await asyncio.sleep(step_sec)
                s = summarize(load.results, code_f, succ, since=t0)
                peak, nsteps = max(peak, s["tps"]), nsteps + 1
                notes.append(f"{lvl:.0%}: {s['tps']:.0f}TPS, 95% {s['p95_ms'] or 0:.0f}ms, 오류 {s['error_rate'] or 0:.2%}")
                if threshold is None and ((s["error_rate"] or 0) > limits["err"] or (s["p95_ms"] or 0) > limits["p95"]):
                    threshold = target_tps * lvl
                lvl += step
            load.stop()
            await t_run
            notes.insert(0, f"임계 부하: {threshold:.0f}TPS 부근" if threshold else "단계 증가 구간에서 기준 초과 없음")
        else:
            load.set_tps(target_tps * level)
            secs = duration * scale
            if sc_conf.get("during"):
                t_run = asyncio.create_task(load.run(secs))
                await asyncio.sleep(secs / 2)
                await run_hook(sc_conf.get("during"), log)
                await t_run
            else:
                await load.run(secs)
    finally:
        await run_hook(sc_conf.get("after"), log)
        stop.set()
        if cpu_task:
            await cpu_task
    s = summarize(load.results, code_f, succ)
    if ramp:
        s["tps"] = peak          # 단계 증가형은 도달한 최대 처리량
        duration = duration * nsteps
    s["cpu_max"] = max(cpu) / 100 if cpu else None
    errs = {}
    for _, _, r in load.results:
        c = r.code(code_f)
        exp = r.expect if isinstance(r.expect, list) else ([r.expect] if r.expect else succ)
        if c not in [str(e) for e in exp]:
            errs[c] = errs.get(c, 0) + 1
    if errs:
        notes.append("오류 분포: " + ", ".join(f"{k} {v}건" for k, v in sorted(errs.items(), key=lambda x: -x[1])[:5]))
    notes.append(f"총 {s['count']}건 송신, 실제 수행 {duration * scale:.0f}초" + (f" (설계 {duration:.0f}초의 {scale:g}배)" if scale != 1 else ""))
    notes.append(mix_counts(load.results))
    return s, "; ".join(notes)


def run(cfg, book, scale=1.0, only=None, log=print):
    t = book.table(X.SHEET_PERF, "시나리오 ID")
    inp = book.inputs(X.SHEET_PERF, t.header_row)
    target = float(X.find_input(inp, "목표", "TPS", default=cfg.get("performance", {}).get("target_tps", 100)))
    limits = {"err": float(X.find_input(inp, "오류율", default=0.001)),
              "p95": float(X.find_input(inp, "95%", default=1000))}
    scs = cfg.get("performance", {}).get("scenarios", {})
    done = []
    for r in list(t.rows()):
        sid = str(t.get(r, "시나리오 ID"))
        if only and sid not in only:
            continue
        # 유형별 설정(by_type)이 먼저, 없으면 시나리오 ID별 설정 (자동 생성 ID가 예전 ID와 겹쳐도 유형이 맞는 장애를 씀)
        sc_conf = (cfg.get("performance", {}).get("by_type") or {}).get(str(t.get(r, "유형", "") or "").strip()) or scs.get(sid, {})
        if sc_conf.get("skip"):
            log(f"  {sid}: 설정에서 제외")
            continue
        user_mode = is_user_mode(t.get(r, "부하 방식", "") if t.has("부하 방식") else "")
        level = float(t.get(r, "부하 수준 (목표 대비)", 1.0) or 1.0)
        dur_text = t.get(r, "지속 시간·방법", "")
        duration = float(sc_conf.get("duration_sec") or parse_duration(dur_text))
        ramp = parse_ramp(dur_text)
        if user_mode:
            def num_(c, d):
                try:
                    v = t.get(r, c, None) if t.has(c) else None
                    return float(v) if v not in (None, "") else d
                except (TypeError, ValueError):
                    return d
            users = int(num_("동시 사용자 수", 10))
            u_ramp = num_("다 채우는 시간 (초)", 0)
            loops = int(num_("1명당 보낼 횟수", 1))
            think = num_("생각 시간 (ms)", 0)
            rr, rl, rd = user_plan(users, u_ramp, loops, duration, scale)
            log(f"  {sid}: 동시 사용자 {users}명, 다 채우는 시간 {rr:g}초, 1명당 "
                + (f"{rl}회 (총 {users * rl}건)" if rl else f"{rd:.0f}초 동안 계속"))
        else:
            log(f"  {sid}: 목표 {target * level:.0f}TPS, {duration * scale:.0f}초" + (" (단계 증가)" if ramp else ""))
        from .db import server_view
        sheet_mix = sheet_targets(cfg, book, t, r, log)
        if sheet_mix:                                # 화면(표)에서 고른 인터페이스·비율이 설정 파일 mix보다 우선
            sc_conf = dict(sc_conf, mix=sheet_mix)
        mix = sc_conf.get("mix") or cfg.get("performance", {}).get("mix") or []
        view = server_view(cfg, [m.get("if_id") for m in mix])
        if view is not cfg:                          # 거래가 모두 같은 '대상 서버'로 가면 장애 유발·관리 포트도 그 서버로
            pc = view.get("performance", {})
            sc_conf = (pc.get("by_type") or {}).get(str(t.get(r, "유형", "") or "").strip()) or pc.get("scenarios", {}).get(sid, {})
            if sheet_mix:
                sc_conf = dict(sc_conf, mix=sheet_mix)
            log(f"    대상 서버: {view.get('_server')}")
        try:
            if user_mode:
                s, note = asyncio.run(run_users_scenario(view, sc_conf, users, u_ramp, loops, duration if not loops else None,
                                                         think, scale, log))
            else:
                s, note = asyncio.run(run_scenario(view, sc_conf, target, level, duration, ramp, limits, scale, log))
        except RuntimeError as e:                    # 거래 구성이 모두 '실행 불가' (엔드포인트·방식 미지정)
            if "실행 불가" not in str(e):
                raise
            log(f"    {e}")
            t.set(r, "판정", "실행 불가")
            t.set(r, "관찰 내용·병목", f"[자동 {X.today():%Y-%m-%d}] {e}")
            continue
        t.set(r, "측정 TPS", round(s["tps"], 1))
        t.set(r, "평균 응답 (ms)", round(s["avg_ms"], 1) if s["avg_ms"] is not None else None)
        t.set(r, "95% 응답 (ms)", round(s["p95_ms"], 1) if s["p95_ms"] is not None else None)
        t.set(r, "오류율", round(s["error_rate"], 5) if s["error_rate"] is not None else None)
        if s["cpu_max"] is not None:
            t.set(r, "CPU 최대", round(s["cpu_max"], 3))
        t.set(r, "관찰 내용·병목", f"[자동 {X.today():%Y-%m-%d}] {note}")
        if not t.has("실행 구분") and hasattr(t, "ensure_col"):
            t.ensure_col("실행 구분")
        if t.has("실행 구분"):
            if scale >= 1:
                mark = "정식 실행"
            elif user_mode and loops:
                mark = (f"⚡ 짧은 실행 (설계 {users}명×{loops}회={users * loops}건 → {users}명×{rl}회={users * rl}건, "
                        f"판정은 참고용)")
            else:
                mark = short_mark(scale, duration, duration * scale)
            t.set(r, "실행 구분", mark)
        log(f"    → {s['tps']:.1f}TPS, 평균 {s['avg_ms'] or 0:.1f}ms, 95% {s['p95_ms'] or 0:.1f}ms, 오류율 {s['error_rate'] or 0:.3%}")
        done.append({"id": sid, **{k: v for k, v in s.items()}, "note": note})
    return done
