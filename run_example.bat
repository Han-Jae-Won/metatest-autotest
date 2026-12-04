@echo off
chcp 65001 >nul
rem 모의 서버로 전체 단계를 시험 실행합니다. 실제 측정 때는 --scale 옵션을 빼세요.
if not exist config.yaml copy config.example.yaml config.yaml
start "모의 기관 서버" python -m metatest simulate -c config.yaml
timeout /t 2 >nul
python -m metatest all -c config.yaml -x %1 --scale 0.005
pause
