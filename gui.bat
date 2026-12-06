@echo off
chcp 65001 >nul
cd /d %~dp0
rem 테스트 통제 GUI. 필요: pip install -r requirements.txt
python metatest_gui.py
if errorlevel 1 pause
