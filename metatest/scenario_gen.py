"""성능 시나리오·장애복구 시나리오 자동 만들기.

인터페이스 목록을 보고 '어떤 연계가 있는지'(FEP/EAI, 동기/비동기/배치·파일)에 맞는 표준 시나리오를 넣는다.
- 성능: 부하 수준은 '목표 TPS(피크)' 기준값 대비 비율로 적는다. 부하 TPS·판정은 기준값으로 자동 계산된다.
- 장애복구: 연계 종류마다 일어날 수 있는 장애 유형을 넣는다. 판정은 '허용 절체·복구 시간'과 대사 결과로 계산된다.

이미 같은 유형(과 대상)이 있으면 건너뛴다. 그래서 여러 번 눌러도 중복되지 않는다.
시나리오 ID는 지금 있는 가장 큰 번호 다음부터 붙인다 (PT-11, DR-13 …).
장애를 실제로 일으키는 방법(hook)은 설정 파일의 failover.scenarios(ID별) 또는 failover.by_type(장애 유형별)에서 찾는다.
"""
import re

from . import excel_io as X

# (조건, 유형, 대상, 부하 수준, 지속 시간·방법, 확인 내용)
PERF_TEMPLATES = [
    ("any", "기준선", "전체 혼합", 0.1, "30분", "부하가 거의 없을 때 거래 유형별 응답시간 (다른 시나리오의 비교 기준)"),
    ("any", "평시 부하", "전체 혼합", 0.5, "1시간", "평소 거래량에서 응답시간·오류율 기준을 지키는지"),
    ("any", "피크 부하", "전체 혼합", 1.0, "1시간", "목표 TPS(월말·이벤트 피크)에서 기준을 지키는지"),
    ("any", "단계 증가", "전체 혼합", 2.0, "50%에서 10분마다 25%p씩 증가", "응답 지연·타임아웃·오류가 시작되는 한계 TPS"),
    ("any", "한계(스트레스)", "전체 혼합", 1.5, "30분", "목표를 넘는 부하에서 죽지 않고 처리하거나 안전하게 거절하는지"),
    ("any", "장시간(내구)", "전체 혼합", 1.0, "8시간", "메모리 누수, 커넥션·스레드 고갈, 큐 적체가 없는지"),
    ("fep_sync", "순간 폭주", "FEP 동기 거래", 1.5, "0%에서 즉시 상승, 10분", "갑자기 몰린 거래를 쌓아 두었다가 몇 분 안에 해소하는지"),
    ("fep", "대외기관 응답 지연", "FEP 대외기관", 1.0, "30분, 기관 응답 3초 지연", "상대가 느려도 세션·스레드가 고갈되지 않고 다른 기관 거래에 영향이 없는지"),
    ("async", "비동기 대량 전송", "비동기 연계", 1.0, "30분", "큐 적체량과 소진 시간, 메시지 유실 없음"),
    ("batch", "배치·파일 대량 전송", "배치·파일 연계", 1.0, "최대 파일 크기 1회 전송", "전송 시간이 배치 시간 안에 끝나는지, 온라인 거래 응답에 영향이 없는지"),
    ("any", "부하 중 메타 배포", "메타 → FEP·EAI", 1.0, "30분, 중간에 배포 1회", "배포하는 동안 거래 오류 0건, 응답시간 영향이 작은지"),
]

TXN_RECON = "거래고유번호 기준으로 송수신 로그, 거래 원장 DB, 상대 기관 거래내역을 1건씩 대사"
MSG_RECON = "메시지 ID 기준으로 송신 로그, 큐 적재·소진 내역, 수신 시스템 DB 대사"

# (조건, 장애 유형, 대상, 장애 유발 방법, 장애 중 기대 동작, 복구 후 기대 결과, 대사 기준)
DR_TEMPLATES = [
    ("fep", "대외 회선 단절", "FEP 대외 회선", "부하 중 회선(주·백업 모두) 차단 후 복구",
     "타임아웃 처리, 내부에 오류 응답, 거래를 '불명'으로 기록", "자동 재접속, 불명 거래는 재조회·망취소로 확정", TXN_RECON),
    ("fep", "대외 회선 절체", "FEP 대외 회선", "주회선만 차단", "백업 회선으로 자동 절체, 거래 지속",
     "주회선 복구 후 원복, 절체 구간 거래 정상", TXN_RECON),
    ("fep", "대외기관 무응답", "FEP 대외기관", "기관이 받기만 하고 응답하지 않게 함",
     "기관 타임아웃 응답, 원장에 '불명' 기록", "재조회 배치가 불명 거래를 확정, 중복 승인 없음", TXN_RECON),
    ("fep", "대외기관 회선 단절", "FEP 대외기관", "기관 쪽 연결을 끊음",
     "FEP가 '기관 연결 불가'로 바로 거절", "기관 복구 후 정상 거래, 끊긴 순간의 불명 거래 확정", TXN_RECON),
    ("fep", "처리 후 응답 끊김", "FEP", "처리는 하고 응답만 보내지 않게 함",
     "요청 측은 타임아웃, 원장은 처리됨", "재전송하면 원거래 결과를 돌려주고 중복 처리 없음", TXN_RECON),
    ("fep", "FEP 프로세스 비정상 종료", "FEP 런타임", "처리 중 프로세스 강제 종료 (kill -9)",
     "이중화 노드가 처리를 이어감", "재기동 후 처리 중이던 거래 재처리, 중복 없음", TXN_RECON),
    ("fep", "FEP 서버 다운", "FEP 액티브 노드", "서버 전원 차단 또는 OS 종료", "스탠바이 노드로 절체",
     "원 노드 복구 후 재합류, 거래 정합성 유지", TXN_RECON),
    ("eai", "EAI 프로세스 종료", "EAI 어댑터", "어댑터 프로세스 강제 종료", "메시지가 큐에 보존됨",
     "재기동 후 쌓인 메시지를 순서대로 처리, 유실 없음", MSG_RECON),
    ("async", "EAI 큐 장애", "큐 매니저", "큐 매니저 중단", "송신 측 재시도, 영속 메시지 보존",
     "복구 후 메시지 유실·중복 없음", MSG_RECON),
    ("eai", "대내 수신 시스템 다운", "대내 수신 시스템", "수신 시스템 중단", "정해진 횟수 재시도 후 오류 큐 적재",
     "시스템 복구 후 오류 큐 재처리 완료", MSG_RECON),
    ("batch", "파일 전송 중단", "배치·파일 연계", "파일 전송 도중 연결 차단",
     "전송 실패 기록, 받은 쪽은 불완전 파일을 처리하지 않음", "재전송(또는 이어받기)으로 건수·금액 일치", "파일 헤더·트레일러의 건수·금액과 수신 처리 결과 대사"),
    ("any", "내부 네트워크 지연", "FEP·EAI 구간", "구간 지연(예: 4000ms)·패킷 손실 주입",
     "타임아웃 기준대로 처리, 시스템 다운 없음", "지연이 풀리면 응답시간 회복, 타임아웃 거래 확정", "타임아웃 거래 목록과 거래 원장 DB 상태 대사"),
    ("any", "DB 장애", "거래 로그 DB", "DB 세션 차단 또는 DB 절체", "거래 처리 지속 또는 안전한 거절, 로그 버퍼링",
     "복구 후 거래 로그 누락 없음", "거래 원장 DB와 FEP·EAI 로그의 건수·금액 대사"),
    ("any", "메타시스템 장애", "메타시스템", "메타 서버 중단", "FEP·EAI는 이미 받은 메타 정보로 거래 지속",
     "복구 후 메타 정보와 런타임 정보 일치", "메타 배포 이력과 런타임 적재 버전 비교"),
    ("any", "잘못된 메타 배포", "메타 → FEP·EAI", "오류가 있는 레이아웃을 배포", "오류 감지 및 알림",
     "롤백 후 정상 거래 재개, 오류 구간 거래 확정", "배포·롤백 이력과 런타임 버전 비교, 오류 구간 거래 대사"),
]


def profile(ifs):
    """인터페이스 목록 → 있는 연계 종류 {'fep', 'eai', 'fep_sync', 'async', 'batch', 'any'}"""
    kinds = {"any"}
    for r in ifs.rows():
        if_id = str(ifs.get(r, "인터페이스 ID") or "").strip()
        if not if_id or if_id.startswith("["):
            continue
        k = str(ifs.get(r, "구분", "") or "").upper()
        m = str(ifs.get(r, "연계 방식", "") or "")
        if "FEP" in k:
            kinds.add("fep")
            if not m or ("동기" in m and "비동기" not in m):
                kinds.add("fep_sync")
        if "EAI" in k:
            kinds.add("eai")
        if "비동기" in m:
            kinds.add("async")
        if "배치" in m or "파일" in m:
            kinds.add("batch")
    return kinds


def _next_id(t, prefix):
    nums = [int(m.group(1)) for r in t.rows() for m in [re.match(rf"{prefix}-(\d+)$", str(t.get(r, "시나리오 ID") or ""))] if m]
    return max(nums, default=0) + 1


def run(cfg, book, what=("perf", "dr"), log=print):
    ifs = book.table(X.SHEET_IFS, "인터페이스 ID")
    kinds = profile(ifs)
    if kinds == {"any"}:
        log("  인터페이스 목록이 비어 있어 시나리오를 만들지 않았습니다.")
        return {"perf": 0, "dr": 0}
    log(f"  인터페이스 목록에서 찾은 연계 종류: {', '.join(sorted(kinds - {'any'}))}")
    out = {"perf": 0, "dr": 0}
    if "perf" in what:
        t = book.table(X.SHEET_PERF, "시나리오 ID")
        have = {str(t.get(r, "유형") or "").strip() for r in t.rows()}
        n, nr = _next_id(t, "PT"), t.last_row() + 1
        for cond, kind, target, level, dur, check in PERF_TEMPLATES:
            if cond not in kinds or kind in have:
                continue
            row = {"시나리오 ID": f"PT-{n:02d}", "유형": kind, "대상": target, "부하 방식": "초당 건수(TPS)", "부하 수준 (목표 대비)": level,
                   "지속 시간·방법": dur, "확인 내용": check, "판정": "미측정"}
            for k, v in row.items():
                if t.has(k):
                    t.set(nr, k, v)
            log(f"  성능 {row['시나리오 ID']} {kind} (목표의 {level:.0%}, {dur})")
            n, nr, out["perf"] = n + 1, nr + 1, out["perf"] + 1
    if "dr" in what:
        t = book.table(X.SHEET_DR, "시나리오 ID")
        have = {str(t.get(r, "장애 유형") or "").strip() for r in t.rows()}
        n, nr = _next_id(t, "DR"), t.last_row() + 1
        for cond, kind, target, how, during, after, recon in DR_TEMPLATES:
            if cond not in kinds or kind in have:
                continue
            row = {"시나리오 ID": f"DR-{n:02d}", "장애 유형": kind, "대상": target, "장애 유발 방법": how,
                   "장애 중 기대 동작": during, "복구 후 기대 결과": after, "대사 기준 (로그·DB)": recon, "판정": "미측정"}
            for k, v in row.items():
                if t.has(k):
                    t.set(nr, k, v)
            log(f"  장애복구 {row['시나리오 ID']} {kind}")
            n, nr, out["dr"] = n + 1, nr + 1, out["dr"] + 1
    if not out["perf"] and not out["dr"]:
        log("  새로 넣을 시나리오가 없습니다 (같은 유형이 이미 모두 있음).")
    return out
