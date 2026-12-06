@echo off
rem 샘플 서버 도커 컨테이너 중지. 원장 데이터를 지우려면 docker_stop.bat reset
chcp 65001 >nul
cd /d "%~dp0sample-server"
if /i "%~1"=="reset" (
  docker compose down -v
  echo 중지하고 원장 데이터^(도커 볼륨^)도 지웠습니다.
) else (
  docker compose down
  echo 중지했습니다. 원장 데이터는 남아 있습니다 ^(초기화: docker_stop.bat reset^).
)
if "%~1"=="" pause
