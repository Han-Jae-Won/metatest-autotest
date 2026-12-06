"""데이터 탑재: 미리 만들어 둔 테스트 데이터를 테스트 DB에 그룹 단위로 넣는다.

- sample: 샘플 서버(sample-server) 연습용. 샘플 서버의 동작(응답코드·test_flag·장애 명령)에 맞춘 케이스·시나리오.
- card:   카드사 FEP·EAI 85개 인터페이스 / 331개 케이스 (samples/카드사_테스트시트_85IF.xlsx).
"""
import json
import os

from . import db as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD_XLSX = os.path.join(ROOT, "samples", "카드사_테스트시트_85IF.xlsx")


def _case(tc, kind, if_id, typ, content, expect_text, data, code, target="가상 대외기관"):
    return {"TC ID": tc, "테스트 단계": "연계", "구분": kind, "인터페이스 ID": if_id, "대상(기관·시스템)": target,
            "시나리오 유형": typ, "테스트 내용": content, "기대 결과": expect_text,
            "요청 데이터": json.dumps(data, ensure_ascii=False) if data is not None else None,
            "기대 응답코드": code, "수행 결과": "미수행"}


def sample_server_data():
    ifs = [
        {"인터페이스 ID": "IF-FEP-001", "인터페이스명": "신용 승인 요청", "구분": "FEP", "대상 기관·시스템": "가상 대외기관", "연계 방식": "동기",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-FEP-002", "인터페이스명": "승인 취소", "구분": "FEP", "대상 기관·시스템": "가상 대외기관", "연계 방식": "동기",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-001", "엔드포인트": "/api/members", "HTTP 메서드": "GET", "인터페이스명": "회원 정보 조회", "구분": "EAI", "대상 기관·시스템": "대내 업무시스템", "연계 방식": "동기",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-003", "엔드포인트": "/api/payments", "HTTP 메서드": "POST", "인터페이스명": "회원 결제 등록", "구분": "EAI", "대상 기관·시스템": "대내 업무시스템", "연계 방식": "동기",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-005", "엔드포인트": "/api/merchant-payments", "HTTP 메서드": "POST", "인터페이스명": "가맹점 결제 등록 (XML 연계)", "구분": "EAI", "대상 기관·시스템": "대내 업무시스템",
         "연계 방식": "동기", "요청 형식": "XML", "응답 형식": "XML", "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-006", "엔드포인트": "/api/settlements", "HTTP 메서드": "PUT", "인터페이스명": "정산 결과 통보 (요청 JSON, 응답 전문)", "구분": "EAI", "대상 기관·시스템": "대내 업무시스템",
         "연계 방식": "동기", "요청 형식": "JSON", "응답 형식": "전문", "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-007", "엔드포인트": "/api/transactions", "HTTP 메서드": "GET", "인터페이스명": "카드 거래내역 조회 (응답 다건: 합계 + 내역 반복)", "구분": "EAI",
         "대상 기관·시스템": "대내 업무시스템", "연계 방식": "동기", "요청 형식": "JSON", "응답 형식": "전문", "요청 구조": "단건", "응답 구조": "단건+다건",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-008", "엔드포인트": "/api/merchants/batch", "HTTP 메서드": "POST", "인터페이스명": "가맹점 일괄 등록 (요청 다건: 건수 + 가맹점 반복)", "구분": "EAI",
         "대상 기관·시스템": "대내 업무시스템", "연계 방식": "동기", "요청 형식": "전문", "응답 형식": "JSON", "요청 구조": "다건", "응답 구조": "단건",
         "메타 등록": "등록", "확인 상태": "확인"},
        {"인터페이스 ID": "IF-EAI-009", "엔드포인트": "/api/payments/batch", "HTTP 메서드": "POST", "인터페이스명": "결제 일괄 승인 (요청 단건+다건: 회원 + 결제 반복)", "구분": "EAI",
         "대상 기관·시스템": "대내 업무시스템", "연계 방식": "동기", "요청 형식": "XML", "응답 형식": "JSON", "요청 구조": "단건+다건",
         "응답 구조": "단건+다건", "메타 등록": "등록", "확인 상태": "확인"},
    ]
    F, E, A = "FEP", "EAI", 10000
    m = {"member_no": "1000012345", "cust_name": "홍길동"}
    inq = {"member_no": "1000012345", "from_date": "20261101", "to_date": "20261201"}

    def pay(*amts):
        return [{"card_no": f"94101234567890{i + 1:02d}", "amount": str(a)} for i, a in enumerate(amts)]

    def mch(n):
        return [{"merchant_no": str(7000000001 + i), "merchant_name": f"가맹점{i + 1:02d}", "fee_rate": "150"} for i in range(n)]
    cases = [
        _case("TC-SMP-F01", F, "IF-FEP-001", "정상", "정상 승인 요청 → 응답 수신", "00 정상 승인, 원장 APPROVED 1건", {"amount": A}, "00"),
        _case("TC-SMP-F02", F, "IF-FEP-001", "경계값", "금액 최대값 (12자리 꽉 채움)", "00, 금액 잘림 없음", {"amount": 999999999999}, "00"),
        _case("TC-SMP-F03", F, "IF-FEP-001", "오류", "기관 승인 거절 (test_flag E1)", "51 거절, 원장 REJECTED", {"amount": A, "test_flag": "E1"}, "51"),
        _case("TC-SMP-F04", F, "IF-FEP-001", "예외", "기관 응답 2초 지연 (test_flag DL)", "타임아웃(3초) 전에 00 수신", {"amount": A, "test_flag": "DL"}, "00"),
        _case("TC-SMP-F05", F, "IF-FEP-001", "예외", "기관이 처리 후 무응답 (test_flag TO)", "도구는 3초 TIMEOUT, FEP는 5초 뒤 68 → 원장 UNKNOWN → 재조회로 확정",
              {"amount": A, "test_flag": "TO"}, "TIMEOUT"),
        _case("TC-SMP-F06", F, "IF-FEP-001", "예외", "타임아웃 후 같은 거래 재전송 (0201)", "원거래 결과 00을 돌려줌, 두 번 처리 안 함",
              {"amount": A, "test_flag": "TO", "_mode": "retransmit"}, "00"),
        _case("TC-SMP-F07", F, "IF-FEP-001", "예외", "기관이 처리도 응답도 안 함 (TA) + 재전송 3회", "끝까지 응답 없음 → 원장은 재조회로 REJECTED(25)",
              {"amount": A, "test_flag": "TA", "_mode": "retransmit", "_retries": 3}, "TIMEOUT"),
        _case("TC-SMP-F08", F, "IF-FEP-001", "예외", "같은 거래고유번호 중복 수신", "두 번째 전문 94 중복 거절", {"amount": A, "_mode": "duplicate"}, "94"),
        _case("TC-SMP-F09", F, "IF-FEP-001", "오류", "전문 길이 오류 (일부러 짧은 전문)", "30 포맷 오류", {"amount": A, "_mode": "malformed"}, "30"),
        _case("TC-SMP-F10", F, "IF-FEP-001", "오류", "알 수 없는 거래구분 (0999)", "12 거래구분 오류", {"amount": A, "msg_type": "0999"}, "12"),
        _case("TC-SMP-F11", F, "IF-FEP-001", "정상", "응답시간 1초 이내", "00, 1000ms 이내", {"amount": A, "_max_ms": 1000}, "00"),
        _case("TC-SMP-F12", F, "IF-FEP-001", "중복", "같은 거래 30건 동시 발사", "승인 1건, 나머지 94, 원장 1건 (BURST_OK)",
              {"amount": A, "_mode": "burst", "_count": 30}, "BURST_OK"),
        _case("TC-SMP-F21", F, "IF-FEP-002", "정상", "승인 후 취소 (0200 → 0420)", "취소 00, 원장 CANCELLED", {"amount": A, "_mode": "cancel"}, "00"),
        _case("TC-SMP-F22", F, "IF-FEP-002", "오류", "원거래 없는 취소", "25 원거래 없음", {"amount": A, "msg_type": "0420"}, "25"),
        _case("TC-SMP-E01", E, "IF-EAI-001", "정상", "회원 정보 조회 정상", "00 정상 처리", {**m, "amount": 0}, "00", "대내 업무시스템"),
        _case("TC-SMP-E02", E, "IF-EAI-001", "오류", "업무 거절 (test_flag E1)", "51 거절", {**m, "amount": 0, "test_flag": "E1"}, "51", "대내 업무시스템"),
        _case("TC-SMP-E03", E, "IF-EAI-001", "예외", "업무시스템 무응답 (test_flag TO)", "도구 TIMEOUT", {**m, "amount": 0, "test_flag": "TO"}, "TIMEOUT",
              "대내 업무시스템"),
        _case("TC-SMP-E04", E, "IF-EAI-001", "예외", "같은 거래 중복 요청", "94 중복 거절", {**m, "amount": 0, "_mode": "duplicate"}, "94", "대내 업무시스템"),
        _case("TC-SMP-E11", E, "IF-EAI-003", "정상", "회원 결제 등록 정상 (한글 고객명)", "00, 고객명 그대로 응답", {**m, "amount": 5000}, "00",
              "대내 업무시스템"),
        _case("TC-SMP-E12", E, "IF-EAI-003", "예외", "업무시스템 2초 지연 (test_flag DL)", "타임아웃 전에 00", {**m, "amount": 5000, "test_flag": "DL"}, "00",
              "대내 업무시스템"),
        _case("TC-SMP-E13", E, "IF-EAI-003", "정상", "등록 후 취소", "취소 00", {**m, "amount": 5000, "_mode": "cancel"}, "00", "대내 업무시스템"),
        _case("TC-SMP-E21", E, "IF-EAI-005", "정상", "XML 요청 → XML 응답 정상", "00, XML로 응답", {**m, "amount": 7000}, "00", "대내 업무시스템"),
        _case("TC-SMP-E22", E, "IF-EAI-005", "오류", "XML 업무 거절 (test_flag E1)", "51 거절", {**m, "amount": 7000, "test_flag": "E1"}, "51",
              "대내 업무시스템"),
        _case("TC-SMP-E31", E, "IF-EAI-006", "정상", "JSON 요청 → 고정길이 전문 응답", "00, 전문 응답을 레이아웃대로 읽음", {**m, "amount": 3000}, "00",
              "대내 업무시스템"),
        _case("TC-SMP-E41", E, "IF-EAI-007", "정상", "[응답 다건] 거래내역 3건 조회", "00, 내역 3건 + 합계", {**inq, "req_cnt": 3, "_resp_count": 3}, "00",
              "대내 업무시스템"),
        _case("TC-SMP-E42", E, "IF-EAI-007", "경계값", "[응답 다건] 조회 결과 0건", "00, 내역 0건 (빈 반복을 제대로 읽는지)",
              {**inq, "req_cnt": 0, "_resp_count": 0}, "00", "대내 업무시스템"),
        _case("TC-SMP-E43", E, "IF-EAI-007", "경계값", "[응답 다건] 최대 20건", "00, 내역 20건 (가장 긴 응답 전문)", {**inq, "req_cnt": 20, "_resp_count": 20},
              "00", "대내 업무시스템"),
        _case("TC-SMP-E44", E, "IF-EAI-007", "오류", "[응답 다건] 최대 초과 21건 요청", "14 건수 초과", {**inq, "req_cnt": 21}, "14", "대내 업무시스템"),
        _case("TC-SMP-E45", E, "IF-EAI-007", "오류", "없는 회원 조회", "13 회원 없음, 내역 0건", {**inq, "member_no": "0000000000", "_resp_count": 0}, "13",
              "대내 업무시스템"),
        _case("TC-SMP-E51", E, "IF-EAI-008", "정상", "[요청 다건] 가맹점 2건 등록", "00, 성공 2건", {"items": mch(2)}, "00", "대내 업무시스템"),
        _case("TC-SMP-E52", E, "IF-EAI-008", "경계값", "[요청 다건] 1건만", "00", {"items": mch(1)}, "00", "대내 업무시스템"),
        _case("TC-SMP-E53", E, "IF-EAI-008", "경계값", "[요청 다건] 최대 20건", "00, 가장 긴 요청 전문", {"items": mch(20)}, "00", "대내 업무시스템"),
        _case("TC-SMP-E54", E, "IF-EAI-008", "오류", "[요청 다건] 최대 초과 21건", "14 건수 초과 (도구는 형식 오류 테스트로 그대로 보냄)",
              {"items": mch(21), "_mode": "loose"}, "14|30", "대내 업무시스템"),
        _case("TC-SMP-E55", E, "IF-EAI-008", "경계값", "[요청 다건] 0건", "13 등록할 자료 없음", {"items": []}, "13", "대내 업무시스템"),
        _case("TC-SMP-E56", E, "IF-EAI-008", "오류", "[요청 다건] 일부 행 오류 (수수료율 2000)", "52 일부 실패, 성공 1·실패 1",
              {"items": [mch(1)[0], {**mch(2)[1], "fee_rate": "2000"}]}, "52", "대내 업무시스템"),
        _case("TC-SMP-E57", E, "IF-EAI-008", "오류", "[요청 다건] 건수 항목과 실제 행 수 불일치", "30 포맷 오류",
              {"items": mch(2), "_mode": "count_mismatch"}, "30", "대내 업무시스템"),
        _case("TC-SMP-E61", E, "IF-EAI-009", "정상", "[요청 단건+다건] 회원 1명 + 결제 3건", "00, 응답 결과 3건",
              {**m, "items": pay(10000, 20000, 30000), "_resp_count": 3}, "00", "대내 업무시스템"),
        _case("TC-SMP-E62", E, "IF-EAI-009", "경계값", "[요청 단건+다건] 결제 1건", "00, 응답 결과 1건",
              {**m, "items": pay(5000), "_resp_count": 1}, "00", "대내 업무시스템"),
        _case("TC-SMP-E63", E, "IF-EAI-009", "오류", "[요청 단건+다건] 한 건만 금액 초과 (200만 원)", "52 일부 실패, 건별 결과 00·51",
              {**m, "items": pay(10000, 2000000), "_resp_count": 2}, "52", "대내 업무시스템"),
        _case("TC-SMP-E64", E, "IF-EAI-009", "경계값", "[요청 단건+다건] 단건 항목만, 결제 0건", "13 승인할 결제 없음",
              {**m, "items": []}, "13", "대내 업무시스템"),
        _case("TC-SMP-E65", E, "IF-EAI-009", "오류", "[요청 단건+다건] 단건 항목 오류 (회원번호 0)", "13 회원 없음",
              {"member_no": "0000000000", "cust_name": "홍길동", "items": pay(10000)}, "13", "대내 업무시스템"),
        _case("TC-SMP-E66", E, "IF-EAI-009", "오류", "[요청 단건+다건] 건수 항목과 실제 행 수 불일치", "30 포맷 오류",
              {**m, "items": pay(10000, 20000), "_mode": "count_mismatch"}, "30", "대내 업무시스템"),
        _case("TC-SMP-E71", E, "IF-EAI-001", "오류", "[엔드포인트] 조회(GET) 주소에 POST로 보냄", "HTTP 405 방식 틀림",
              {**m, "_method": "POST"}, "HTTP_405", "대내 업무시스템"),
        _case("TC-SMP-E72", E, "IF-EAI-003", "오류", "[엔드포인트] 없는 주소로 보냄", "HTTP 404 없는 주소",
              {**m, "amount": A, "_endpoint": "/api/nothing"}, "HTTP_404", "대내 업무시스템"),
        _case("TC-SMP-X99", F, "IF-FEP-001", "정상", "[연습] 일부러 틀린 기대값 → 결함 자동 등록 확인", "실패 + 결함관리대장 자동 등록",
              {"amount": A}, "05"),
        _case("TC-SMP-M01", F, "IF-FEP-001", "예외", "[수동] 재전송 중 원응답이 늦게 도착", "늦은 응답을 버리고 재전송 결과 하나만 반영", None, None),
    ]
    perf = [
        {"시나리오 ID": "PT-01", "유형": "기준선", "대상": "전체 혼합", "부하 수준 (목표 대비)": 0.1, "지속 시간·방법": "30분",
         "확인 내용": "부하가 거의 없을 때 응답시간 (비교 기준)"},
        {"시나리오 ID": "PT-02", "유형": "평시 부하", "대상": "전체 혼합", "부하 수준 (목표 대비)": 0.5, "지속 시간·방법": "1시간",
         "확인 내용": "평소 거래량에서 안정적인지"},
        {"시나리오 ID": "PT-03", "유형": "피크 부하", "대상": "전체 혼합", "부하 수준 (목표 대비)": 1, "지속 시간·방법": "1시간",
         "확인 내용": "목표 TPS를 기준 안에서 처리하는지"},
        {"시나리오 ID": "PT-04", "유형": "단계 증가", "대상": "전체 혼합", "부하 수준 (목표 대비)": 2,
         "지속 시간·방법": "50%에서 10분마다 25%p씩 증가", "확인 내용": "어디서 기준을 넘는지 (한계점)"},
        {"시나리오 ID": "PT-08", "유형": "대외기관 응답 지연", "대상": "전체 혼합", "부하 수준 (목표 대비)": 1,
         "지속 시간·방법": "30분, 기관 응답 1.5초 지연", "확인 내용": "[연습] 상대가 느릴 때 → 응답시간 기준 초과로 부적합이 나와야 함"},
        {"시나리오 ID": "PT-10", "유형": "부하 중 메타 배포", "대상": "전체 혼합", "부하 수준 (목표 대비)": 0.5, "지속 시간·방법": "30분",
         "확인 내용": "부하 중 설정 배포가 거래를 끊지 않는지"},
    ]
    dr = [
        {"시나리오 ID": "DR-01", "장애 유형": "대외 회선 단절", "대상": "FEP 전문 포트", "장애 유발 방법": "FEP DOWN 5초 → UP",
         "장애 중 기대 동작": "연결 오류, 처리된 거래 없음", "복구 후 기대 결과": "재전송으로 모든 거래 확정", "대사 기준 (로그·DB)": "거래고유번호 기준 원장 대사"},
        {"시나리오 ID": "DR-02", "장애 유형": "대외기관 무응답", "대상": "가상 대외기관", "장애 유발 방법": "기관 BLACKHOLE 5초 → NORMAL",
         "장애 중 기대 동작": "FEP가 5초 뒤 68, 원장 UNKNOWN", "복구 후 기대 결과": "재조회 배치가 UNKNOWN을 확정", "대사 기준 (로그·DB)": "거래고유번호 기준 원장 대사"},
        {"시나리오 ID": "DR-03", "장애 유형": "처리 후 응답 끊김", "대상": "FEP", "장애 유발 방법": "FEP DROPREPLY 5초 → NORMAL",
         "장애 중 기대 동작": "처리는 되고 응답만 끊김", "복구 후 기대 결과": "재전송하면 원거래 결과, 중복 처리 없음", "대사 기준 (로그·DB)": "거래고유번호 기준 원장 대사"},
        {"시나리오 ID": "DR-05", "장애 유형": "대외기관 회선 단절", "대상": "가상 대외기관", "장애 유발 방법": "기관 DOWN 5초 → UP",
         "장애 중 기대 동작": "FEP가 91(기관 연결 불가)로 즉시 거절", "복구 후 기대 결과": "직후 몇 건 불명 → 약 15초 뒤 재조회로 확정",
         "대사 기준 (로그·DB)": "거래고유번호 기준 원장 대사 (배치 후 재대사)"},
        {"시나리오 ID": "DR-11", "장애 유형": "내부 네트워크 지연", "대상": "FEP", "장애 유발 방법": "FEP DELAY 4000ms 5초 → NORMAL",
         "장애 중 기대 동작": "도구 TIMEOUT 증가", "복구 후 기대 결과": "재전송으로 확정, 중복 없음", "대사 기준 (로그·DB)": "거래고유번호 기준 원장 대사"},
    ]
    settings = {D.SHEET_PERF: [("목표 TPS (피크)", 200), ("평균 응답시간 기준 (ms)", 300), ("95% 응답시간 기준 (ms)", 1000),
                               ("허용 오류율", 0.001), ("CPU 최대 사용률 기준", 0.7)],
                D.SHEET_DR: [("허용 절체·복구 시간 (초)", 30), ("장애 유발 시 부하 조건", "목표 TPS의 50% 유지")]}
    return {D.SHEET_IFS: ifs, D.SHEET_CASES: cases, D.SHEET_DEFECTS: [], D.SHEET_PERF: perf, D.SHEET_DR: dr}, settings


DATASETS = {
    "sample": {"그룹": "샘플 서버 연습", "제목": "샘플 서버 연습 데이터",
               "설명": "샘플 서버(sample-server)의 동작에 맞춘 연습용 데이터. 인터페이스 9개(JSON·XML·전문 형식, 단건·다건·단건+다건 포함), 케이스 46개(정상·거절·지연·무응답·재전송·중복·"
                     "포맷 오류·취소·동시 발사·결함 연습), 성능 시나리오 6개, 장애·복구 시나리오 5개. 설정 파일 config.sample-server.yaml과 짝."},
    "card": {"그룹": "카드사 FEP·EAI 85개", "제목": "카드사 FEP·EAI 85개 인터페이스",
             "설명": "카드사 대내외 인터페이스 85개(FEP 56, EAI 29, 가정값)와 테스트 케이스 331건, 성능 시나리오 10개, 장애·복구 시나리오 12개. "
                   "실제 기관·시스템 정보가 아닌 일반적인 카드사 기준의 가정이므로 실제 목록으로 고쳐 쓰세요."},
}


def load_dataset(db, key, group=None, replace=True, log=print):
    """준비된 데이터를 group(없으면 데이터의 기본 그룹 이름)에 넣는다. replace=False 면 같은 ID만 고치고 나머지는 추가(합치기)."""
    info = DATASETS[key]
    new_group = (group or info["그룹"]) not in db.group_names()
    group = group or info["그룹"]
    if key == "sample":
        data, settings = sample_server_data()
        done = db.load_rows(group, data, settings, desc=info["설명"] if new_group else None, replace=replace)
    else:
        if not os.path.exists(CARD_XLSX):
            raise FileNotFoundError(f"카드사 데이터 파일이 없습니다: {CARD_XLSX}")
        done = db.import_excel(CARD_XLSX, replace=replace, log=log, group=group)
        db.create_group(group, info["설명"] if new_group else None)
    db.fill_formats(group)                       # 형식이 빈 인터페이스: FEP = 전문, EAI = JSON
    if key == "card":                            # 가정 데이터: EAI(HTTP)는 샘플 서버 기본 주소 /if/{ID}, POST 로 채움
        n = db.fill_endpoints(group, "/if/{IF_ID}", "POST", only_kind="EAI")
        if n:
            log(f"EAI 인터페이스 {n}개에 엔드포인트 /if/인터페이스ID · POST 를 가정값으로 채움 (실제 주소로 바꾸세요)")
    return group, done
