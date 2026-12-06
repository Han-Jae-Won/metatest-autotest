"""1단계 → 2단계: 인터페이스목록 시트를 읽어 테스트케이스 시트에 표준 케이스를 자동으로 넣는다.

이미 케이스가 있는 인터페이스 ID는 건너뛴다. 케이스 템플릿은 설정 파일 case_templates에서
구분(FEP/EAI)과 연계 방식(동기/비동기/배치·파일)별로 정한다. 'FEP·배치'처럼 구분·방식 키가 있으면 그것을,
없으면 구분 키(FEP/EAI)를 쓴다. 템플릿의 요청 데이터에 있는 {IF_ID}는 인터페이스 ID로 바뀐다.
요청 데이터가 없는 템플릿은 사람이 직접 하는 케이스(수동)로 들어간다.
"""
import json

from . import excel_io as X

DEFAULT_TEMPLATES = {
    "FEP": [
        {"유형": "정상", "내용": "정상 요청 전문 송신 후 응답 수신", "기대": "정상 응답코드 수신", "요청": {"amount": 10000}, "코드": "00"},
        {"유형": "오류", "내용": "기관 오류 응답코드 회신", "기대": "매핑된 내부 코드로 변환", "요청": {"amount": 10000, "test_flag": "E1"}, "코드": "!00"},
        {"유형": "예외", "내용": "기관 무응답(타임아웃)", "기대": "타임아웃 처리, 거래 상태 기록", "요청": {"amount": 10000, "test_flag": "TO"}, "코드": "TIMEOUT"},
        {"유형": "오류", "내용": "전문 포맷 오류(길이 부족)", "기대": "포맷 오류 처리", "요청": {"amount": 10000, "_mode": "malformed"}, "코드": "30|CONN_ERROR|TIMEOUT"},
        {"유형": "경계값", "내용": "금액 최대값", "기대": "정상 처리, 값 잘림 없음", "요청": {"amount": 999999999999}, "코드": "00"},
        {"유형": "예외", "내용": "같은 거래고유번호 중복 송신", "기대": "중복 감지, 이중 처리 없음", "요청": {"amount": 10000, "_mode": "duplicate"}, "코드": "94"},
        {"유형": "예외", "내용": "타임아웃 후 재전송", "기대": "원거래 결과 회신, 이중 처리 없음", "요청": {"amount": 10000, "test_flag": "TO", "_mode": "retransmit"}, "코드": "00"},
        {"유형": "정상", "내용": "원거래 후 취소 전문", "기대": "원거래와 매칭되어 취소", "요청": {"amount": 10000, "_mode": "cancel"}, "코드": "00"},
    ],
    "EAI": [
        {"유형": "정상", "내용": "요청·응답 정상", "기대": "정상 응답", "요청": {"amount": 10000}, "코드": "00"},
        {"유형": "오류", "내용": "수신 측 오류 응답", "기대": "오류 코드 전달", "요청": {"amount": 10000, "test_flag": "E1"}, "코드": "!00"},
        {"유형": "예외", "내용": "수신 측 무응답", "기대": "타임아웃 처리", "요청": {"amount": 10000, "test_flag": "TO"}, "코드": "TIMEOUT"},
        {"유형": "경계값", "내용": "필드 최대 길이 값", "기대": "정상 처리, 값 잘림 없음", "요청": {"amount": 999999999999}, "코드": "00"},
    ],
}
_ASYNC = [
    {"유형": "정상", "내용": "메시지 송신 후 수신 측 처리 확인", "기대": "수신 측에 1건 처리, 처리 결과 회신(또는 상태 갱신)"},
    {"유형": "예외", "내용": "수신 측 중단 중 송신 후 재기동", "기대": "큐에 보존 후 재기동 시 처리, 유실 없음"},
    {"유형": "예외", "내용": "같은 메시지 ID 재송신", "기대": "중복 처리 없음"},
]
_BATCH = [
    {"유형": "정상", "내용": "정상 파일 생성·전송·수신 처리", "기대": "헤더·트레일러 건수·금액이 데이터부와 일치, 전량 처리"},
    {"유형": "오류", "내용": "건수·금액이 틀린 파일 수신", "기대": "파일 전체 거부 또는 오류 보고, 부분 처리 없음"},
    {"유형": "예외", "내용": "전송 중 끊김 후 재전송", "기대": "재전송분만 처리, 중복 반영 없음"},
]
for _k in ("FEP", "EAI"):
    DEFAULT_TEMPLATES[f"{_k}·비동기"] = _ASYNC
    DEFAULT_TEMPLATES[f"{_k}·배치"] = _BATCH


def _mode_key(mode):
    m = str(mode or "")
    if "배치" in m or "파일" in m:
        return "배치"
    if "비동기" in m:
        return "비동기"
    return ""


def run(cfg, book, log=print):
    ifs = book.table(X.SHEET_IFS, "인터페이스 ID")
    cases = book.table(X.SHEET_CASES, "TC ID")
    cases.ensure_col("요청 데이터")
    cases.ensure_col("기대 응답코드")
    templates = cfg.get("case_templates") or DEFAULT_TEMPLATES
    have = {str(cases.get(r, "인터페이스 ID")) for r in cases.rows()}
    nr = cases.last_row() + 1
    added = 0
    for r in ifs.rows():
        if_id = str(ifs.get(r, "인터페이스 ID")).strip()
        kind = str(ifs.get(r, "구분", "FEP")).strip().upper()
        if not if_id or if_id.startswith("[") or if_id in have:
            continue
        target = ifs.get(r, "대상 기관·시스템", "")
        mk = _mode_key(ifs.get(r, "연계 방식", ""))
        tps = templates.get(f"{kind}·{mk}") if mk else None
        if tps is None:
            tps = templates.get(kind, [])
        for i, tp in enumerate(tps, 1):
            req = json.loads(json.dumps(tp["요청"]).replace("{IF_ID}", if_id)) if tp.get("요청") is not None else None
            row = {"TC ID": f"TC-{if_id}-{i:02d}", "테스트 단계": "연계", "구분": kind, "인터페이스 ID": if_id,
                   "대상(기관·시스템)": target, "시나리오 유형": tp["유형"], "테스트 내용": tp["내용"],
                   "기대 결과": tp["기대"], "수행 결과": "미수행",
                   "요청 데이터": json.dumps(req, ensure_ascii=False) if req is not None else None,
                   "기대 응답코드": tp.get("코드")}
            for k, v in row.items():
                if cases.has(k):
                    cases.set(nr, k, v)
            nr += 1
            added += 1
        log(f"  {if_id} ({kind}{'·' + mk if mk else ''}): 케이스 {len(tps)}건 추가" + ("" if mk == "" else " (수동 확인 케이스)"))
    return added
