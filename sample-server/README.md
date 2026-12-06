# 샘플 FEP·EAI 서버 (Spring Boot)

metatest 툴을 **실제 서버처럼 동작하는 대상**에 돌려 보기 위한 샘플 중계 서버입니다.
파이썬 모의 서버(`python -m metatest simulate`)는 응답만 흉내 내지만, 이 서버는 실제 FEP처럼
**대내 수신 → 중복 체크 → 원장 기록 → 대외기관 중계 → 타임아웃·재조회·망취소 → 원장 확정** 흐름을 거칩니다.
결함이 나왔을 때 전문 로그와 Java 소스를 따라가며 원인을 찾는 연습용입니다.

> 실제 기관 규격이 없어 전문 레이아웃·응답코드·처리 규칙은 모두 **가정**입니다. 실제 시스템과 다릅니다.

## 구성

```
[metatest / 대내 채널] --TCP 4자리 길이헤더+88바이트(9100)--> [FEP] --TCP 같은 전문(9200)--> [가상 대외기관]
[metatest / 대내 채널] --HTTP JSON POST /if/{ID}(9102)-----> [EAI] --> [대내 업무시스템(내장 스텁)]
                                                              │
                                                     원장 DB (기본 SQLite data/fep-ledger.db)
```

| 프로세스 | 포트 | 역할 |
| --- | --- | --- |
| FEP·EAI (기본 프로파일) | 9100 전문, 9101 관리, 9102 HTTP | 수신·중계·원장. `/if/{인터페이스ID}`, `/ledger/{거래번호}`, `/ledger`, `/actuator/health` |
| 가상 대외기관 (`institution` 프로파일) | 9200 전문, 9201 관리 | 기관 원장(`data/institution.db`), test_flag 규칙으로 응답 |

포트·전문 레이아웃·관리 명령이 파이썬 모의 서버와 같아서 **툴 코드는 그대로** 쓰고 설정 파일만
`config.sample-server.yaml`로 바꾸면 됩니다. (모의 서버와 동시에 띄우면 포트가 겹칩니다.)

## EAI 요청·응답 형식

`POST /if/{인터페이스ID}`는 요청을 Content-Type으로, 응답을 Accept로 구분합니다.
- `application/json` (기본): 필드 이름으로 주고받음
- `application/xml`: `<message><필드>값</필드>...</message>` (요청 루트 이름은 아무거나)
- `text/plain`: 고정길이 전문. 레이아웃은 `application.yml`의 `app.eai.layout` (툴 config의 `layouts.eai_json`과 같음), EUC-KR
- 형식이 틀리거나 전문 길이가 다르면 응답코드 30(포맷 오류)

## REST 주소 (/api/...)

`POST /if/{인터페이스ID}`(그리고 `GET /if/{ID}?항목=값`) 말고도 실제 시스템처럼 주소와 방식이 정해진 경로가 있습니다.
방식이 틀리면 405(Allow 헤더), 없는 주소면 404. GET은 쿼리 문자열이 요청 항목입니다 (반복 행은 JSON 배열 글).

| 방식 | 주소 | 인터페이스 |
|---|---|---|
| GET | /api/members | IF-EAI-001 회원 정보 조회 |
| POST | /api/payments | IF-EAI-003 회원 결제 등록 |
| POST | /api/merchant-payments | IF-EAI-005 가맹점 결제 등록 (XML) |
| PUT | /api/settlements | IF-EAI-006 정산 결과 통보 |
| GET | /api/transactions | IF-EAI-007 카드 거래내역 조회 |
| POST | /api/merchants/batch | IF-EAI-008 가맹점 일괄 등록 |
| POST | /api/payments/batch | IF-EAI-009 결제 일괄 승인 |

## 다건·단건+다건 인터페이스 (IF-EAI-007, 008, 009)

`eai/MultiRecord.java`가 처리합니다. 형식은 위와 같이 Content-Type/Accept로 정합니다.
- IF-EAI-007 거래내역 조회: 요청 `member_no`, `req_cnt` → 응답 `member_no`, `total_amt`, `rec_cnt` + `records`(최대 20줄, XML 태그 `rec`). 단건+다건 구조.
  회원번호가 0/공백이면 13, req_cnt > 20이면 14.
- IF-EAI-008 가맹점 일괄 등록: 요청 `item_cnt` + `items`(최대 20줄, XML 태그 `merchant`) → 응답 처리 건수. 다건 구조.
  건수 칸과 실제 줄 수가 다르면 30, 0건이면 13, 20건 초과면 14, 수수료율 > 1000이 섞이면 52(일부 실패).
- IF-EAI-009 결제 일괄 승인: 요청 `member_no`, `cust_name`, `item_cnt` + `items`(카드번호·금액, 최대 20줄, XML 태그 `pay`) →
  응답 `total_amt`, `ok_cnt`, `fail_cnt`, `item_cnt` + `items`(순번·금액·결과코드). 요청·응답 모두 단건+다건.
  금액 0 또는 100만 원 초과·카드번호 없음인 건만 51, 하나라도 있으면 전체 52. 건수 불일치 30, 회원번호 0 또는 0건 13, 20건 초과 14, E1 51.
- `test_flag`: TO/TA = 8초 지연(툴에서는 68·타임아웃), DL = 2초 지연, E1 = 51 거절.

## 실행

Java 21 필요.

```
cd sample-server
mvn package -DskipTests          # target/sample-fep-server.jar (사내망에서 Maven이 막히면 미리 빌드한 jar를 target 폴더에 넣는다)
run-institution.bat              # 창 1: 가상 대외기관 (리눅스: ./run-institution.sh)
run-fep.bat                      # 창 2: FEP + EAI
```

툴 실행 (툴 폴더에서):
```
python -m metatest all -c config.sample-server.yaml -x samples\예시_테스트.xlsx --scale 0.005
```
원장 대사는 HTTP 조회 API(`http://127.0.0.1:9102/ledger/status`)로 하므로 DB 파일 경로를 맞출 필요가 없습니다.

### 도커로 실행

Windows에서는 툴 폴더의 **`docker_start.bat`**(기동: Docker 확인 → jar 준비 → `docker compose up -d --build` → 준비될 때까지 대기 → 상태 표시)과
**`docker_stop.bat`**(중지, `docker_stop.bat reset`이면 원장 데이터까지 삭제)을 더블클릭하면 됩니다. 명령으로 하려면:

```
cd sample-server
mvn package -DskipTests              # 또는 미리 빌드한 jar 를 target/ 에 복사 (이미지는 이 jar 로 만든다)
docker compose up -d --build         # institution(9200/9201) → healthy 확인 후 fep(9100/9101/9102)
docker compose ps                    # 둘 다 (healthy) 면 준비 완료
docker compose logs -f fep           # 콘솔 로그. 파일 로그는 ./logs 에도 남는다
docker compose down                  # 중지 (원장은 볼륨에 남음. 초기화하려면 down -v)
```

- 원장 SQLite 는 도커 볼륨 `fep-data`에 둡니다. Windows 폴더에 두면 컨테이너와 파일 잠금이 맞지 않아 깨질 수 있어서입니다.
  툴은 HTTP 조회 API(`POST /ledger/status`)로 원장을 읽으므로 로컬 실행과 설정이 같습니다.
- 기관 대사: `docker compose cp fep:/app/data/. 원장복사` 후 `python tools/recon.py 원장복사` (GUI의 '기관 대사' 버튼이 이 순서로 함)
- 컨테이너 안에서 소스부터 빌드하려면 `docker build -f Dockerfile.build -t sample-fep-server .` (컨테이너가 Maven Central 에 접속 가능해야 함)
- 검증: Linux Docker 29 에서 `docker compose up` 후 툴 전체 실행, 결과가 로컬 jar 실행과 같았음. Windows Docker Desktop 은 미검증

GUI: 툴 폴더의 `metatest_gui.py`(또는 `gui.bat`)에서 서버 시작·중지, 장애 주입, 테스트 실행을 버튼으로 할 수 있습니다.

## 거래 처리 규칙

| 거래구분 (`msg_type`) | FEP 처리 | 응답 |
| --- | --- | --- |
| 0200 승인 | `txn_dedup`에 거래번호 선점 → 원장 `PENDING` → 기관 송신 → 응답코드로 `APPROVED`/`REJECTED` | 0210 |
| 0201 재전송 | 원거래가 확정이면 그 결과 회신, 미확정이면 기관에 재전송, 원거래가 없으면 신규로 처리 | 0211 |
| 0420 취소 | 승인된 원거래만 기관에 취소 → `CANCELLED` | 0430 |
| (내부) 0600 결과 조회 | 재조회 배치가 기관에 보냄. 기관에 없으면 25 → 미처리 확정 | 0610 |

기관 응답이 `app.fep.institution-timeout-ms`(기본 5초) 안에 없으면 원장 `UNKNOWN`, 응답코드 68.
툴의 `timeout_sec`(3초)이 더 짧아 툴은 TIMEOUT으로 봅니다. 이후 확정은 둘 중 하나:
- `timeout-action: INQUIRY`(기본): 재조회 배치(`UnknownTxnResolver`)가 10초마다 15초 지난 `UNKNOWN`을 0600으로 조회해 확정
- `timeout-action: NET_CANCEL`: 즉시 기관에 망취소(0420)를 보내고 `CANCELLED`

### 응답코드 (가정)

| 코드 | 의미 | 코드 | 의미 |
| --- | --- | --- | --- |
| 00 | 정상 | 30 | 전문 포맷 오류(길이 불일치) |
| 12 | 거래구분 오류 | 51 | 기관 승인 거절 |
| 25 | 원거래 없음·취소 불가 | 68 | 기관 응답시간 초과 |
| 27 | 이미 취소된 거래 | 91 | 기관 연결 불가 |
| 94 | 중복 거래 | | |

### 원장 상태

`PENDING`(기관 응답 대기) → `APPROVED` / `REJECTED` / `UNKNOWN`(보냈는데 결과 모름) → `CANCELLED`.
툴의 대사(`final_statuses`)는 `APPROVED, REJECTED, CANCELLED`만 확정으로 칩니다.

### 테스트 플래그 (가상 대외기관·내장 업무시스템 전용)

`test_flag` = `E1` 거절(51), `TO` 승인 후 응답 안 함, `TA` 처리도 응답도 안 함, `DL` 2초 지연.

## 관리 포트 (장애·결함 재현)

`echo 명령 | nc 127.0.0.1 9101` 또는 툴 hook `{type: sim, command: ..., admin: 127.0.0.1:9101}`.

| 명령 | FEP(9101) | 기관(9201) |
| --- | --- | --- |
| `DOWN` / `UP` | 대내 수신 포트 닫기·열기 (연결 모두 끊음) | 기관 포트 닫기·열기 (회선 단절) |
| `BLACKHOLE` | 받기만 하고 응답 안 함 | 같음 → FEP 기관 타임아웃 |
| `DELAY ms` | 응답 전 지연 | 같음 |
| `DROPREPLY` | 처리 후 응답 직전 연결 끊음 | 같음 |
| `BUGDUP` | **결함 재현**: 원장에 같은 거래 2행 기록 | - |
| `RACEDUP` | **결함 재현**: 중복 체크를 '조회 후 저장'으로 바꿔 동시 요청이 통과 | - |
| `NORMAL` / `STATUS` | 정상화 / 상태 확인 | 같음 |

## 로그 읽기

| 파일 | 내용 |
| --- | --- |
| `logs/fep-message.log` | 전문 원문. `IN`(툴→FEP), `INST-REQ`(FEP→기관), `INST-RES`, `OUT`(FEP→툴), `INST-TO`(기관 무응답), `INST-EOF`, `DROP`, `EAI-IN/OUT`, `BK-REQ/RES` |
| `logs/fep-app.log` | 처리 흐름. 모든 줄에 `[거래고유번호]` (MDC). 중복 거절, 무응답→UNKNOWN, 재조회 확정, 망취소 |
| `logs/inst-message.log`, `logs/inst-app.log` | 가상 대외기관 쪽 |

결함 하나를 볼 때: 툴 결과의 거래번호로 `grep 거래번호 logs/*.log` → 네 지점(IN / INST-REQ / INST-RES / OUT)의 값과 시각을 비교 → 해당 처리 소스(`TransactionService`)를 따라갑니다.

기관 대사: `python tools/recon.py data` (FEP 원장과 기관 원장을 거래번호로 비교, 불일치 유형별 건수와 예시 거래번호)

## 연습 시나리오 (검증하며 실제로 나온 현상)

1. **동시 발사로 이중 처리 찾기**: `echo RACEDUP | nc 127.0.0.1 9101` 후
   `python -m metatest burst -c config.sample-server.yaml --if IF-FEP-001 -n 30`.
   파이썬 모의 서버와 달리 응답은 승인 1건, 중복 거절 29건으로 정상처럼 보입니다. 기관이 자체 중복 체크로 막았기 때문입니다.
   그런데 FEP 원장에는 30행이 생겨 `BURST_DOUBLE`. **응답만 보면 놓치고 원장 대사로만 잡히는 결함**입니다.
   원인 위치: `TransactionService.approve()`의 RACEDUP 분기 (`exists()` 후 `sleep` 후 `insertPending()`).
2. **기관 회선 단절 중 대사 불일치 (DR-05)**: 기관 `DOWN` 순간 FEP가 풀에 들고 있던 연결로 보낸 거래가
   `INST-EOF` → `UNKNOWN`이 됩니다. 툴이 장애 직후 원장을 읽으면 '상태 불명'으로 나와 대사 불일치,
   15초쯤 뒤 재조회 배치가 기관에 0600으로 물어 '25 원거래 없음' → `REJECTED`로 확정합니다.
   → 대사 시점(배치 주기 이후 재대사), 끊긴 연결 재사용 문제를 결함으로 볼지 논의할 거리.
3. **망취소 경합**: `--app.fep.timeout-action=NET_CANCEL`로 띄우고 TC-FEP-010(TO 후 재전송).
   재전송이 먼저 승인을 확정한 뒤 원 거래의 타임아웃이 나면 망취소를 보내면 안 됩니다.
   처음 작성한 코드는 이 경우에도 망취소를 보내 **FEP 승인 / 기관 취소** 불일치가 났고,
   `relay()`의 무응답 처리에서 상태 전환 건수(`n > 0`)를 확인하도록 고쳤습니다. 이런 경합이 실제 FEP에서 자주 보는 결함 유형입니다.
4. **원장 이중 기록**: `BUGDUP` 후 아무 장애 시나리오를 돌리면 대사에서 '중복 처리 건수'가 올라갑니다.

## 소스 구조

```
src/main/java/com/sample/fep/
  SampleServerApplication.java   프로파일로 역할 선택 (기본 FEP+EAI, institution)
  common/  Layout(고정길이 조립·분해, 한글 바이트 계산)  Frame(길이헤더)  Codes(응답코드·상태)
           TcpListener(연결당 가상 스레드)  AdminServer(관리 포트)  ControlState  MessageLog
  fep/     FepServer(9100 수신)  TransactionService(핵심 로직)  LedgerRepository(원장 SQL)
           InstitutionClient(기관 연결 풀)  UnknownTxnResolver(재조회 배치)
  eai/     EaiController(/if/{ID})  InternalBackend(대내 업무시스템 스텁)
  institution/ InstitutionServer(가상 기관)  InstitutionLedger
src/main/resources/
  application.yml(레이아웃·포트·타임아웃)  application-institution.yml
  application-postgres.yml / application-mysql.yml  schema-*.sql  logback-spring.xml
```

## 다른 DB 쓰기

- PostgreSQL: `--spring.profiles.active=postgres` (+ `DB_URL`, `DB_USER`, `DB_PASSWORD`). 툴 설정 `failover.db`는 `driver: psycopg2`.
- MySQL: `--spring.profiles.active=mysql`. 툴은 `driver: pymysql`.
- Oracle: pom에 `com.oracle.database.jdbc:ojdbc11` 추가, `schema-oracle.sql` 작성(`seq`는 `GENERATED ALWAYS AS IDENTITY`), `spring.sql.init.platform: oracle`. 툴은 `driver: oracledb`.

## 검증 결과 (2026-12-05, 리눅스, 로컬 단일 PC)

`python -m metatest all -c config.sample-server.yaml -x 예시_테스트.xlsx --scale 0.005` 결과:

- 기능: 15건 중 14건 성공. 실패 1건은 결함 자동 등록 확인용으로 일부러 틀린 기대값(TC-FEP-099)
- 동시 발사 30건: `BURST_OK` (승인 1, 중복 거절 29, 원장 1행). `RACEDUP`에서는 `BURST_DOUBLE`(원장 30행)
- 성능: 20 / 100 / 200 / 400 TPS 모두 오류 0%, 95% 응답 8ms 이하. 기관 1.5초 지연 시 36 TPS(동시 연결 50개 한계)
- 장애: DR-01(FEP 단절), DR-03(응답 직전 종료), DR-11(4초 지연), DR-02(기관 무응답) 대사 일치.
  DR-05(기관 단절)은 8~15건 상태 불명 → 재조회 배치가 15초 뒤 확정 (연습 시나리오 2)
- 도커: 2026-12-06 Linux에서 같은 결과 확인. PostgreSQL·MySQL 프로파일은 실행 확인 안 함
