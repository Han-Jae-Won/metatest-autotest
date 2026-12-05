"""Claude 시트와 같은 구조의 예시 엑셀을 만든다 (모의 서버로 시험 실행용)."""
import json
import sys

import openpyxl

out = sys.argv[1] if len(sys.argv) > 1 else "sample_테스트.xlsx"
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "요약"
ws["B2"] = "요약 시트는 Claude 시트에서 수식으로 계산됩니다"

ifs = wb.create_sheet("인터페이스목록")
ifs.append(["인터페이스 ID", "인터페이스명", "구분", "대상 기관·시스템", "연계 방식", "메타 등록", "케이스 수", "성공 수", "커버리지"])
ifs.append(["IF-FEP-001", "승인 요청", "FEP", "모의기관", "동기", "등록"])
ifs.append(["IF-EAI-001", "회원정보 조회", "EAI", "모의 대내", "동기", "등록"])

tc = wb.create_sheet("테스트케이스")
tc.append(["TC ID", "테스트 단계", "구분", "인터페이스 ID", "대상(기관·시스템)", "시나리오 유형", "테스트 내용", "기대 결과",
           "수행 결과", "결함 ID", "실제 결과", "수행자", "수행일", "요청 데이터", "기대 응답코드"])
rows = [
    ("TC-FEP-001", "정상", "정상 요청 전문 송신 후 응답 수신", {"amount": 10000}, "00"),
    ("TC-FEP-002", "오류", "기관 오류 응답코드 회신", {"amount": 10000, "test_flag": "E1"}, "51"),
    ("TC-FEP-003", "예외", "기관 무응답(타임아웃)", {"amount": 10000, "test_flag": "TO"}, "TIMEOUT"),
    ("TC-FEP-004", "오류", "전문 포맷 오류", {"amount": 10000, "_mode": "malformed"}, "30"),
    ("TC-FEP-005", "경계값", "금액 최대값", {"amount": 999999999999}, "00"),
    ("TC-FEP-006", "정상", "취소 전문", {"amount": 10000, "_mode": "cancel"}, "00"),
    ("TC-FEP-007", "예외", "중복 수신", {"amount": 10000, "_mode": "duplicate"}, "94"),
    ("TC-FEP-010", "예외", "타임아웃 후 재전송", {"amount": 10000, "test_flag": "TO", "_mode": "retransmit"}, "00"),
    ("TC-FEP-012", "오류", "재전송 허용 횟수 초과", {"amount": 10000, "test_flag": "TA", "_mode": "retransmit", "_retries": 3}, "TIMEOUT"),
    ("TC-FEP-020", "중복", "같은 거래 30건 동시 발사 (이중 승인 없음)", {"amount": 10000, "_mode": "burst", "_count": 30}, "BURST_OK"),
    ("TC-FEP-099", "정상", "일부러 틀린 기대값 (결함 자동 등록 확인용)", {"amount": 10000}, "05"),
    ("TC-FEP-011", "예외", "재전송 중 원응답 도착 (수동)", None, None),
]
for tid, typ, desc, req, code in rows:
    tc.append([tid, "연계", "FEP", "IF-FEP-001", "모의기관", typ, desc, "", "미수행", None, None, None, None,
               json.dumps(req, ensure_ascii=False) if req else None, code])

df = wb.create_sheet("결함관리대장")
df.append(["결함 ID", "TC ID", "등급", "상태", "원인 구분", "결함 내용", "재현 절차·로그", "등록자", "등록일",
           "담당 개발자", "원인·조치 내용", "조치일", "재검증 결과", "재검증일"])

pf = wb.create_sheet("성능테스트")
for r in (["성능 기준 (예시값, 고객사 협의 후 수정)"], ["목표 TPS (피크)", 200], ["평균 응답시간 기준 (ms)", 300],
          ["95% 응답시간 기준 (ms)", 1000], ["허용 오류율", 0.001], ["CPU 최대 사용률 기준", 0.7], [], ["성능 테스트 시나리오"]):
    pf.append(r)
pf.append(["시나리오 ID", "유형", "대상", "부하 수준 (목표 대비)", "부하 TPS", "지속 시간·방법", "확인 내용", "측정 TPS",
           "평균 응답 (ms)", "95% 응답 (ms)", "오류율", "CPU 최대", "판정", "관찰 내용·병목"])
perf = [("PT-01", "기준선", 0.1, "30분"), ("PT-02", "평시 부하", 0.5, "1시간"), ("PT-03", "피크 부하", 1.0, "1시간"),
        ("PT-04", "단계 증가", 2.0, "50%에서 10분마다 25%p씩 증가"), ("PT-08", "대외기관 응답 지연", 1.0, "30분, 기관 응답 [3]초 지연")]
for i, (sid, typ, lvl, dur) in enumerate(perf):
    r = 10 + i
    pf.append([sid, typ, "전체 혼합", lvl, f"=$B$2*D{r}", dur, "", None, None, None, None, None,
               f'=IF(COUNT(H{r}:L{r})=0,"미측정",IF(AND(I{r}<=$B$3,J{r}<=$B$4,K{r}<=$B$5,L{r}<=$B$6),"적합","부적합"))'])

dr = wb.create_sheet("장애복구테스트")
for r in (["장애·복구 기준 (예시값, 고객사 협의 후 수정)"], ["허용 절체·복구 시간 (초)", 30], ["장애 유발 시 부하 조건", "목표 TPS의 50% 유지"],
          [], ["장애·복구 테스트 시나리오"]):
    dr.append(r)
dr.append(["시나리오 ID", "장애 유형", "대상", "장애 유발 방법", "장애 중 기대 동작", "복구 후 기대 결과", "장애 시점 거래 수",
           "상태 확정 건수", "상태 불명 건수", "중복 처리 건수", "유실 건수", "절체·복구 시간 (초)", "대사 기준 (로그·DB)", "대사 결과", "판정", "관찰 내용"])
for i, (sid, typ) in enumerate([("DR-01", "대외 회선 단절"), ("DR-03", "FEP 프로세스 비정상 종료"), ("DR-11", "내부 네트워크 지연")]):
    r = 7 + i
    dr.append([sid, typ, "모의", "", "", "", None, None, None, None, None, None, "거래고유번호 기준 대사", None,
               f'=IF(COUNT(G{r}:L{r})=0,"미측정",IF(AND(H{r}=G{r},I{r}=0,J{r}=0,K{r}=0,L{r}<=$B$2,N{r}="일치"),"적합","부적합"))'])
wb.save(out)
print(out)
