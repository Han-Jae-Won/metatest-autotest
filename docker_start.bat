@echo off
rem ============================================================
rem  샘플 FEP·EAI 서버를 도커로 기동하고 준비될 때까지 기다린다.
rem  사용: 더블클릭.  중지는 docker_stop.bat
rem ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/4] Docker 확인
docker info >nul 2>&1
if errorlevel 1 (
  echo   Docker가 실행 중이 아닙니다. Docker Desktop을 켜고 고래 아이콘이 멈춘 뒤 다시 실행하세요.
  goto fail
)

echo [2/4] 서버 jar 확인 (받아 둔 jar가 더 새것이면 바꿈)
if not exist "sample-server\target" mkdir "sample-server\target"
for %%J in ("..\sample-fep-server.jar" "sample-fep-server.jar" "%USERPROFILE%\Downloads\sample-fep-server.jar") do (
  if exist "%%~J" (
    xcopy /D /Y /Q "%%~J" "sample-server\target\" >nul && echo   확인: %%~J
  )
)
if exist "sample-server\target\sample-fep-server.jar" goto jar_ok
where mvn >nul 2>&1
if errorlevel 1 (
  echo   sample-server\target\sample-fep-server.jar 가 없습니다.
  echo   공유 폴더의 sample-fep-server.jar 를 그 위치에 복사하거나, Maven을 설치해 주세요.
  goto fail
)
echo   Maven으로 빌드합니다 (처음에는 몇 분 걸림)
pushd sample-server
call mvn -q -B package -DskipTests
set RC=%errorlevel%
popd
if not "%RC%"=="0" (
  echo   빌드 실패
  goto fail
)
:jar_ok

echo [3/4] 컨테이너 기동 (docker compose up -d --build)
pushd sample-server
docker compose up -d --build --force-recreate
set RC=%errorlevel%
popd
if not "%RC%"=="0" (
  echo   기동 실패. 9100~9102, 9200~9201 포트를 다른 프로그램^(파이썬 모의 서버, 로컬 jar^)이 쓰고 있지 않은지 확인하세요.
  goto fail
)

echo [4/4] 준비 대기 (최대 120초)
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
echo   로그 파일: sample-server\logs
echo   서버 버전 (2026.12.06.5 이상이어야 /api/... 주소가 됨):
curl -s http://127.0.0.1:9102/server-info
echo.
echo   중지: docker_stop.bat
echo.
pushd sample-server
docker compose ps
popd
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
