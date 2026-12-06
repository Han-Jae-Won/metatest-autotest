@echo off
rem ============================================================
rem  소스에서 샘플 서버를 새로 빌드(Maven)하고, 도커 이미지를 다시 만들어 기동한다.
rem  git pull 이나 zip 으로 소스를 새로 받은 뒤 더블클릭.  중지는 docker_stop.bat
rem  필요: JDK 21, Maven(mvn), Docker Desktop
rem ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/6] JDK 21 찾기
call "%~dp0tools\jdk21.bat" || goto fail

echo [2/6] Maven 확인
where mvn >nul 2>&1
if errorlevel 1 (
  echo   mvn 을 찾지 못했습니다. Maven 을 설치하고 bin 폴더를 PATH 에 넣으세요.
  goto fail
)

echo [3/6] Docker 확인
docker info >nul 2>&1
if errorlevel 1 (
  echo   Docker가 실행 중이 아닙니다. Docker Desktop을 켜고 고래 아이콘이 멈춘 뒤 다시 실행하세요.
  goto fail
)

echo [4/6] 소스 빌드 (mvn package, 테스트 생략. 처음에는 몇 분 걸림)
pushd sample-server
call mvn -q -B clean package -DskipTests
set RC=%errorlevel%
popd
if not "%RC%"=="0" (
  echo   빌드 실패. 위 오류를 확인하세요.
  goto fail
)
for %%F in ("sample-server\target\sample-fep-server.jar") do echo   만든 jar: %%~fF  ^(%%~tF, %%~zF 바이트^)

echo [5/6] 예전 컨테이너 내리고 이미지 새로 만들기 (캐시 없이) 후 기동
pushd sample-server
docker compose down
docker compose build --no-cache
if errorlevel 1 (
  popd
  echo   이미지 만들기 실패
  goto fail
)
docker compose up -d --force-recreate
set RC=%errorlevel%
popd
if not "%RC%"=="0" (
  echo   기동 실패. 9100~9102, 9200~9201 포트를 다른 프로그램^(로컬 jar, 파이썬 모의 서버^)이 쓰고 있지 않은지 확인하세요.
  echo   로컬 jar 가 떠 있으면 그 검은 창을 닫거나 local_build_start.bat 대신 이 파일만 쓰세요.
  goto fail
)

echo [6/6] 준비 대기 (최대 120초)
set /a N=0
:wait
set "H="
for /f "delims=" %%h in ('docker inspect -f "{{.State.Health.Status}}" sample-server-fep-1 2^>nul') do set "H=%%h"
if "%H%"=="healthy" goto ready
set /a N+=1
if %N% geq 60 (
  echo   120초 안에 준비되지 않았습니다. 로그: cd sample-server ^&^& docker compose logs fep
  goto fail
)
timeout /t 2 /nobreak >nul
goto wait

:ready
echo.
echo   준비 완료: FEP 9100 / 관리 9101 / EAI 9102, 가상 기관 9200 / 관리 9201
echo   서버 버전 (방금 빌드한 소스의 버전이어야 함):
curl -s http://127.0.0.1:9102/server-info
echo.
echo   중지: docker_stop.bat
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
