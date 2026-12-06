# 메타시스템 인터페이스 자동 테스트 툴 (FEP·EAI)

테스트 문서(엑셀)를 읽어 단계별 테스트를 자동으로 수행하고, 결과를 같은 엑셀에 채워 넣는 독립 실행형 툴입니다.
사내망 PC에서 Python만 있으면 돌아가며, 외부 인터넷 접속이 필요 없습니다.

## 문서와의 연동 방식

1. Claude 시트(테스트 케이스·결함 관리대장)를 **.xlsx로 내려받습니다** (시트 화면의 다운로드).
2. 툴이 그 파일을 읽어 테스트를 수행하고 **같은 파일에 결과를 채웁니다** (실행 전 `_백업_날짜.xlsx` 자동 생성).
3. 결과 파일을 Claude 대화에 올리면 Claude 시트에 반영해 드립니다. 엑셀을 주 문서로 계속 써도 됩니다.

열은 위치가 아니라 **머리글 이름**으로 찾으므로, 열 순서를 바꾸거나 열을 추가해도 됩니다.

| 단계 | 명령 | 읽는 시트 | 채우는 칸 |
| --- | --- | --- | --- |
| 1→2 케이스 생성 | `generate` | 인터페이스목록 | 테스트케이스에 표준 케이스 행 추가 (요청 데이터·기대 응답코드 포함) |
| 2 기능 테스트 | `functional` | 테스트케이스 | 수행 결과, 실제 결과, 수행자, 수행일, 결함 ID / 결함관리대장 자동 등록·재검증 |
| 3 성능 테스트 | `performance` | 성능테스트 (기준값 포함) | 측정 TPS, 평균·95% 응답, 오류율, CPU 최대, 관찰 내용 |
| 4 장애·복구 | `failover` | 장애복구테스트 | 장애 시점 거래 수, 확정·불명·중복·유실 건수, 복구 시간, 대사 결과, 관찰 내용 |

판정·요약 열은 시트의 수식이 계산하므로 툴은 건드리지 않습니다.

## 설치

```
pip install -r requirements.txt        # openpyxl, PyYAML
```
사내망에서 pip가 막혀 있으면 두 패키지의 wheel 파일을 받아 `pip install 파일.whl`로 설치합니다.

## 바로 돌려보기 (모의 기관 서버)

```
copy config.example.yaml config.yaml          # (리눅스: cp)
python -m metatest simulate -c config.yaml    # 창 1: 모의 기관 서버
python -m metatest all -c config.yaml -x 테스트.xlsx --scale 0.005   # 창 2: 전체 실행
```
`--scale 0.005`는 성능 시나리오의 지속 시간(30분, 1시간 등)을 0.5%로 줄여 시험 삼아 돌리는 옵션입니다.
실제 측정 때는 빼고 실행하세요.

## 테스트 통제 GUI

명령줄 대신 창 하나에서 서버 기동부터 결과 확인까지 합니다.

```
python metatest_gui.py        (Windows: gui.bat 더블클릭)
```

| 탭 | 하는 일 |
| --- | --- |
| ① 서버 | 대상 선택(샘플 서버 로컬 jar / 샘플 서버 도커 / 파이썬 모의 서버), 시작·중지, 포트 5개 상태(초록 열림, 주황 장애 주입 중), "처음이라면 이 순서로" 안내 |
| ② 장애·결함 주입 | FEP(9101)·가상 기관(9201) 관리 명령 버튼, 버튼마다 무슨 장애인지 설명, 연습 예시 |
| ③ 테스트 실행 | 케이스 생성·기능·성능·장애복구·전체, `--scale`·`--only`·`--pending`, 동일 거래 동시 발사, JMeter/k6 생성, 결과 요약(성공/실패 색 표시) |
| ④ 단건 전송 | 인터페이스를 고르면 설정 파일의 전문 레이아웃(`request_layout`)으로 입력 칸을 새로 만듦. 엑셀 '정상' 케이스 값으로 미리 채움, 바이트 길이·숫자 검사, 고정길이 전문 미리보기, 재전송·취소, 원장·로그 보기 |
| ⑤ 결과·로그·원장 | 실행 보고서, 거래번호로 전문 로그 검색, 원장 조회·현황, 기관 대사, 엑셀·폴더 열기 |
| ? 도움말 | 처음 시작하기, 용어 사전, 탭별 설명, 테스트 종류별 설명, 응답코드 표, 로그 읽는 법, 연습 시나리오, 문제 해결. 검색어 강조 |
| 💬 챗봇 | 질문에 답하는 도움말 챗봇. 기본은 PC 안의 도움말에서 찾아 답함(인터넷 불필요). Claude 연결 시 AI가 풀어서 답함 |

각 탭 위쪽 파란 띠에 그 화면에서 할 일이 적혀 있고, "? 이 화면 도움말"을 누르면 해당 도움말로 갑니다. 버튼·입력 칸에 마우스를 올리면 설명이 뜹니다.
창 아래 '실행 출력'에 서버와 툴의 출력이 모두 모입니다(빨강 오류, 주황 주의, 초록 성공). 대상 서버를 바꾸면 설정 파일도 맞게 바뀝니다
(샘플 서버 = `config.sample-server.yaml`, 모의 서버 = `config.yaml` 또는 `config.example.yaml`). 선택값은 `gui_settings.json`에 저장됩니다.
파이썬에 tkinter가 있어야 합니다 (Windows 공식 설치본은 기본 포함). 실행 중에는 테스트 엑셀을 Excel에서 닫아 두세요.

**단건 전송 입력 칸 바꾸기**: 인터페이스마다 항목이 다르면 설정 파일 `layouts`에 레이아웃을 추가하고 `interfaces`의 해당 ID(또는 `IF-EAI-*` 같은 패턴)에
`request_layout`을 지정합니다. 항목마다 `label`(화면 이름), `desc`(설명), `values`(고를 값 목록), `example`(기본값), `response: true`(응답 전용, 입력 칸에서 뺌)를 쓸 수 있습니다.
예: `config.sample-server.yaml`의 `fep_std`(FEP 88바이트)와 `eai_json`(EAI, 회원번호·고객명 포함).

**챗봇을 Claude로 답하게 하기 (선택)**: `pip install anthropic` 후 `ant auth login`(브라우저 로그인) 또는 환경변수 `ANTHROPIC_API_KEY` 설정.
챗봇 탭의 "Claude AI로 답하기"를 켜면 됩니다. 기본 모델은 `claude-opus-5-5`(칸에서 변경 가능). 사내망에서 막히거나 인증이 없으면 자동으로 도움말 검색 답변으로 바뀝니다.
"최근 실행 출력 함께 보내기"를 켠 경우에만 실행 출력 40줄이 질문과 함께 외부로 전송됩니다.

![서버 화면](docs/gui_서버.png)
![단건 전송 화면](docs/gui_단건전송.png)
![챗봇 화면](docs/gui_챗봇.png)

## 샘플 FEP·EAI 서버 (Spring Boot)

모의 서버보다 실제에 가까운 대상이 필요하면 `sample-server/`의 Java 서버를 씁니다.
FEP(9100)가 가상 대외기관(9200)으로 실제 중계하고, 원장 DB·중복 체크·타임아웃 후 재조회·망취소·전문 로그를 갖췄습니다.
포트와 관리 명령이 모의 서버와 같아 툴은 `-c config.sample-server.yaml`만 바꿔 돌립니다.
도커로 띄우기: `docker_start.bat` 더블클릭, 끄기: `docker_stop.bat`. 자세한 내용은 [sample-server/README.md](sample-server/README.md).

## 2단계: 케이스 자동화 정의

테스트케이스 시트의 두 열을 채우면 그 케이스는 자동 수행됩니다. 비워 둔 케이스는 수동 케이스로 보고 건너뜁니다.

- **요청 데이터** (JSON): 전문 필드값. 거래고유번호는 비워 두면 자동 채번됩니다.
  제어 키: `_mode` = `normal` | `duplicate`(같은 전문 2회) | `retransmit`(재전송) | `cancel`(원거래 후 취소) | `malformed`(포맷 오류),
  `burst`(같은 거래 동시 발사, 아래 참고), `_count`(동시 건수), `_retries`(재전송 횟수), `_max_ms`(응답시간 상한)
- **기대 응답코드**: `00`, `00|05`(둘 중 하나), `!00`(00이 아닌 응답), `TIMEOUT`, `CONN_ERROR`, `BURST_OK`

예: `{"amount": 10000, "_mode": "duplicate"}` / 기대 `94`

실패하면 결함관리대장에 `DEF-날짜-번호`로 자동 등록되고 케이스의 결함 ID 칸에 연결됩니다.
개발자가 결함 상태를 `수정완료`로 바꾼 뒤 다시 실행하면, 통과 시 재검증 결과 `통과`·상태 `종료`, 실패 시 `실패`·`재오픈`이 기록됩니다.
실패한 것만 다시 돌리려면 `--pending`, 특정 케이스만은 `--only TC-FEP-001,TC-FEP-003`.

> `test_flag`(E1 오류, TO 무응답, TA 처리·응답 없음)는 **모의 서버 전용**입니다. 실제 기관 테스트에서는
> 기관과 약속한 테스트 카드번호·금액 등으로 오류·타임아웃 상황을 만드세요.

## 동일 거래 동시 발사 (이중 승인 검출)

같은 거래고유번호의 전문 N건을 연결마다 미리 준비해 두고 **한순간에** 내보냅니다.
중복 체크가 "조회 후 저장" 방식이라 동시 요청 사이에 틈이 있으면 여러 건이 승인되는데, 순차 재전송 테스트로는 이 결함이 잘 안 보입니다.

```
python -m metatest burst -c config.yaml --if IF-FEP-001 -n 50 --data "{\"amount\": 10000}"
```

- 판정 `BURST_OK`: 승인 1건 이하, 나머지는 중복 거절(`protocol_fields.duplicate_codes`, 기본 `94`), 무응답 0건,
  `failover.db`가 있으면 원장에도 그 거래번호가 1건만 있어야 합니다. 아니면 `BURST_DOUBLE`(종료코드 1).
- 시트에서: 요청 데이터 `{"amount": 10000, "_mode": "burst", "_count": 30}`, 기대 응답코드 `BURST_OK`.
  실제 결과 칸에 `승인 1, 중복 거절 29, 원장 1건` 식으로 기록됩니다.
- 모의 서버로 결함 상황 재현: 관리 포트에 `RACEDUP`을 보내면 중복 체크에 틈이 생겨 30건이 모두 승인되고 `BURST_DOUBLE`이 나옵니다.

## JMeter·k6 스크립트 자동 생성

부하는 성능팀 표준 도구로 돌려야 하는 경우가 많아, 인터페이스목록에서 스크립트를 만들어 줍니다.

```
python -m metatest export-load -c config.yaml -x 테스트.xlsx --out-dir loadtest
```

| 파일 | 내용 |
| --- | --- |
| `load.jmx` | 인터페이스목록의 동기 인터페이스 혼합 부하. FEP는 TCP(JSR223 Groovy로 고정길이 전문 생성, 연결 재사용), EAI는 HTTP. 목표 TPS는 성능테스트 시트 값 |
| `burst_<IF>.jmx` | 동일 거래 동시 발사. Synchronizing Timer로 N개 스레드를 모아 한 번에 보내고, 끝에 승인 건수로 판정 |
| `load_k6.js` | HTTP 인터페이스용 k6 (도착률 기반 `mix`·`ramp`·`burst` 시나리오, 응답시간·오류율 임계값). TCP는 k6가 지원하지 않아 JMeter로 |

실행 예:
```
jmeter -n -t loadtest/load.jmx -Jtps=500 -Jthreads=100 -Jduration=600 -l result.jtl -e -o report
jmeter -n -t loadtest/burst_IF-FEP-001.jmx -Jburst=50
k6 run -e SCENARIO=ramp loadtest/load_k6.js
```

- 요청 값은 그 인터페이스의 `정상` 케이스 요청 데이터, 없으면 `loadgen.default_data`를 씁니다.
- `확인 상태`가 `제외`인 인터페이스와 `[`로 시작하는 자리표시 행은 빠집니다. 비동기·배치도 넣으려면 `--modes 동기,비동기`.
- 접속 정보는 `interfaces` 설정(인터페이스 ID, `"IF-EAI-*"` 같은 와일드카드, `default` 순)에서 가져옵니다.
- 생성 파일은 XML·JS 문법까지 확인했고, JMeter 5.6·k6로 실제 실행 확인은 아직입니다. 처음 쓸 때 모의 서버를 상대로 짧게(`-Jduration=30`) 돌려 보세요.

## DRM이 걸린 엑셀

사내 DRM 파일은 openpyxl이 읽지 못합니다. 툴이 파일 앞부분을 보고 DRM·암호화 여부를 알려 주고, 다음 방법 중 하나로 진행합니다.

1. **Excel로 직접 처리 (Windows, 권장)**: `--excel-com`. 실제 Excel이 파일을 열기 때문에 DRM 클라이언트가 복호화하고,
   결과도 같은 파일에 저장되어 DRM이 유지됩니다. `pip install pywin32` 필요. 실행 중 Excel 창이 뜹니다.
   ```
   python -m metatest functional -c config.yaml -x 테스트.xlsx --excel-com
   ```
2. **CSV 폴더로 처리**: 시트마다 `시트명.csv`(UTF-8)를 한 폴더에 두고 `-x 폴더`로 실행합니다.
   - DRM이 풀린 PC에서 `python -m metatest export-csv -x 테스트.xlsx --csv-dir csv`
   - 또는 Excel에서 시트별로 "CSV UTF-8"로 저장
   - 실행 후 `python -m metatest import-csv -x 테스트.xlsx --csv-dir csv`로 결과를 엑셀에 합칩니다(수식 칸은 그대로 둠).
3. 보안 담당자에게 테스트 문서의 DRM 예외 승인을 받는 방법도 있습니다.

> CSV 방식은 수식이 계산되지 않으므로 요약·판정 수식은 엑셀에 합친 뒤 다시 계산됩니다.
> `--excel-com`은 Linux 개발 환경에서 검증할 수 없어 첫 사용 때 사본으로 한 번 확인해 주세요.

## 3단계: 성능

시트의 목표 TPS, 응답시간·오류율 기준을 읽고, 시나리오별 '부하 수준'과 '지속 시간·방법'대로 부하를 줍니다.
`50%에서 10분마다 25%p씩 증가`처럼 쓰면 단계 증가로 돌며, 기준을 처음 넘는 부하를 관찰 내용에 남깁니다.
거래 구성비는 설정 파일 `performance.mix`, 시나리오별 사전·도중·사후 동작(예: 기관 응답 지연, 부하 중 메타 배포)은
`performance.scenarios`에서 정합니다. CPU는 `cpu_command`(숫자 하나 출력)를 5초마다 실행해 최대값을 기록합니다.

## 4단계: 장애·복구와 대사

시나리오마다 부하를 건 상태에서 장애를 일으키고(`inject`), 복구한 뒤(`recover`), 다음을 자동으로 합니다.

1. 장애 구간에 보낸 거래를 모두 기록
2. 응답을 못 받은 거래는 재전송(재조회)으로 상태 확정
3. 툴의 송신 기록과 **DB 거래 원장을 거래고유번호로 1건씩 대사** → 확정·불명·중복·유실 건수, 대사 결과(일치/불일치)
4. 첫 실패부터 첫 정상 응답까지를 절체·복구 시간으로 기록

장애 유발 방법은 `failover.scenarios`에 시나리오 ID별로 씁니다.
`type: shell`(예: `ssh fep01 "sudo systemctl stop fep"`), `type: manual`(운영자가 케이블 분리 후 Enter), `type: sim`(모의 서버).
설정이 없는 시나리오는 건너뜁니다. DB 접속은 `failover.db`에 드라이버(oracledb, pymysql 등)와 조회 SQL을 넣습니다.

## 실제 환경 적용 체크리스트

- [ ] `layouts`: 메타시스템의 전문 레이아웃(필드명·길이·타입)으로 교체
- [ ] `protocol_fields`: 거래고유번호·전문구분·응답코드 필드명, 재전송·취소 전문구분 코드
- [ ] `interfaces`: 인터페이스 ID별 접속 주소 (TCP 길이헤더 자리수, HTTP URL)
- [ ] 큐(MQ) 연계는 HTTP 게이트웨이를 두거나 `transport.py`에 어댑터 추가
- [ ] `protocol_fields.duplicate_codes`: 기관·FEP의 중복 거래 거절 응답코드
- [ ] `failover.db`: 거래 원장 조회 계정(읽기 전용)과 SQL
- [ ] 장애 유발 명령은 운영 영향이 없는 테스트 환경에서만, 관계 부서 협의 후 사용

## 결과물

- 엑셀: 입력 파일에 결과 반영 (실행 전 백업 1부)
- `results/run_날짜.md`: 실행 보고서 (단계별 표)
- `results/run_날짜.json`: 케이스별 요청·응답 상세 기록 (감사·재현용)
