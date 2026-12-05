@echo off
rem FEP(9100, 관리 9101) + EAI(9102). 가상 대외기관을 먼저 띄운 뒤 실행.
chcp 65001 > nul
java -jar target\sample-fep-server.jar
