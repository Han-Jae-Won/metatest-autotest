@echo off
rem ============================================================
rem  소스에서 샘플 서버를 새로 빌드(Maven)하고, 이 PC에서 java로 다시 켠다 (도커 없이).
rem  떠 있는 예전 샘플 서버(9100~9102, 9200~9201)는 먼저 끈다.
rem  필요: JDK 21, Maven(mvn)
rem ============================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/5] JDK 21 찾기
call "%~dp0tools\jdk21.bat" || goto fail

echo [2/5] Maven 확인
where mvn >nul 2>&1
if errorlevel 1 (
  echo   mvn 을 찾지 못했습니다. Maven 을 설치하고 bin 폴더를 PATH 에 넣으세요.
  goto fail
)

echo [3/5] 떠 있는 예전 샘플 서버 끄기 (jar 파일이 잠겨 있으면 빌드가 실패하므로 먼저)
for %%P in (9101 9201) do (
  powershell -NoProfile -Command "try{$c=New-Object Net.Sockets.TcpClient('127.0.0.1',%%P);$w=New-Object IO.StreamWriter($c.GetStream());$w.WriteLine('SHUTDOWN');$w.Flush();Start-Sleep -m 300;$c.Close()}catch{}" >nul 2>&1
)
timeout /t 2 /nobreak >nul
for %%P in (9100 9101 9102 9200 9201) do (
  for /f "tokens=5" %%I in ('netstat -ano -p TCP ^| findstr /r /c:":%%P .*LISTENING"') do (
    tasklist /FI "PID eq %%I" /NH | findstr /i "java.exe javaw.exe" >nul && (
      echo   포트 %%P 를 쓰는 예전 java 종료: PID %%I
      taskkill /PID %%I /F >nul 2>&1
    ) || echo   포트 %%P 는 java 가 아닌 프로그램^(도커 등^)이 쓰고 있습니다. 도커면 docker_stop.bat 를 먼저 실행하세요.
  )
)

echo [4/5] 소스 빌드 (mvn package, 테스트 생략. 처음에는 몇 분 걸림)
pushd sample-server
call mvn -q -B clean package -DskipTests
set RC=%errorlevel%
popd
if not "%RC%"=="0" (
  echo   빌드 실패. 위 오류를 확인하세요. ^(도커로 띄운 서버가 포트를 쓰고 있으면 docker_stop.bat 먼저^)
  goto fail
)
for %%F in ("sample-server\target\sample-fep-server.jar") do echo   만든 jar: %%~fF  ^(%%~tF^)

echo [5/5] 기동: 가상 기관(9200) 먼저, 그다음 FEP·EAI(9100·9102). 각각 새 창으로 뜹니다
pushd sample-server
start "샘플 가상 기관 9200 (이 창을 닫으면 꺼짐)" "%JAVA_HOME%\bin\java" -Dfile.encoding=UTF-8 -jar target\sample-fep-server.jar --spring.profiles.active=institution
timeout /t 8 /nobreak >nul
start "샘플 FEP·EAI 9100·9102 (이 창을 닫으면 꺼짐)" "%JAVA_HOME%\bin\java" -Dfile.encoding=UTF-8 -jar target\sample-fep-server.jar
popd
set /a N=0
:wait
curl -s -o nul http://127.0.0.1:9102/server-info && goto ready
set /a N+=1
if %N% geq 45 (
  echo   90초 안에 준비되지 않았습니다. 새로 뜬 창의 오류를 확인하세요.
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
echo   끄기: 새로 뜬 두 창을 닫거나 GUI 서버 화면의 ■ 끄기
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
