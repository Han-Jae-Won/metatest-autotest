@echo off
rem ============================================================
rem  JDK 21 이상을 찾아 JAVA_HOME·PATH를 맞춘다 (다른 bat에서 call 로 부름).
rem  시스템 JAVA_HOME이 JDK 8 이어도, 사용자 JAVA_HOME이나 흔한 설치 폴더의 JDK 21을 찾아 쓴다.
rem  찾으면 errorlevel 0, 못 찾으면 1
rem ============================================================
call :check "%JAVA_HOME%" && goto found
for /d %%D in ("%ProgramFiles%\Java\jdk-2*" "%ProgramFiles%\Eclipse Adoptium\jdk-2*" "%ProgramFiles%\Microsoft\jdk-2*" "%ProgramFiles%\Zulu\zulu-2*" "%ProgramFiles%\Amazon Corretto\jdk2*" "%USERPROFILE%\.jdks\*2*" "%LOCALAPPDATA%\Programs\Eclipse Adoptium\jdk-2*") do (
  call :check "%%~D" && goto found
)
for /f "delims=" %%J in ('where java 2^>nul') do (
  call :check "%%~dpJ.." && goto found
)
echo   JDK 21 을 찾지 못했습니다. https://adoptium.net 에서 JDK 21 을 설치하거나 JAVA_HOME 을 JDK 21 폴더로 정하세요.
exit /b 1

:found
set "PATH=%JAVA_HOME%\bin;%PATH%"
echo   JDK: %JAVA_HOME%
exit /b 0

:check
if "%~1"=="" exit /b 1
if not exist "%~1\bin\java.exe" exit /b 1
"%~1\bin\java.exe" -version 2>&1 | findstr /r /c:"version \"2[1-9]" /c:"version \"[3-9][0-9]" >nul || exit /b 1
for %%P in ("%~1") do set "JAVA_HOME=%%~fP"
exit /b 0
