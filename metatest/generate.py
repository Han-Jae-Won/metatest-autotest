"""1단계 → 2단계: 인터페이스목록 시트를 읽어 테스트케이스 시트에 표준 케이스를 자동으로 넣는다.

이미 케이스가 있는 인터페이스 ID는 건너뛴다. 케이스 템플릿은 설정 파일 case_templates에서
구분(FEP/EAI)별로 정한다. 템플릿의 요청 데이터에 있는 {IF_ID}는 인터페이스 ID로 바뀐다.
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
        for i, tp in enumerate(templates.get(kind, []), 1):
            req = json.loads(json.dumps(tp["요청"]).replace("{IF_ID}", if_id))
            row = {"TC ID": f"TC-{if_id}-{i:02d}", "테스트 단계": "연계", "구분": kind, "인터페이스 ID": if_id,
                   "대상(기관·시스템)": target, "시나리오 유형": tp["유형"], "테스트 내용": tp["내용"],
                   "기대 결과": tp["기대"], "수행 결과": "미수행",
                   "요청 데이터": json.dumps(req, ensure_ascii=False), "기대 응답코드": tp["코드"]}
            for k, v in row.items():
                if cases.has(k):
                    cases.set(nr, k, v)
            nr += 1
            added += 1
        log(f"  {if_id} ({kind}): 케이스 {len(templates.get(kind, []))}건 추가")
    return added
