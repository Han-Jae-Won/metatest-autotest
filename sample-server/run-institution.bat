@echo off
rem 가상 대외기관 (9200, 관리 9201). 먼저 띄운다.
chcp 65001 > nul
java -jar target\sample-fep-server.jar --spring.profiles.active=institution
