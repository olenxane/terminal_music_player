@echo off
setlocal enabledelayedexpansion
rem ============================================================
rem JVM regression tests: compile src+tests with kotlinc, run on JVM
rem Mirrors the real build chain: aapt2 generates R classes, vendor
rem libs are on the classpath (MusicPlayer references androidx.media3).
rem Sources are staged to an ASCII path first: kotlinc cannot open
rem CJK paths (same reason as build.bat staging).
rem ============================================================

set "PROJ=%~dp0.."
set "STAGE=F:\env\tmp_tplayer_test"
set "SDK=F:\env\android-sdk"
set "BT=%SDK%\build-tools\35.0.0"
set "AJAR=%SDK%\platforms\android-35\android.jar"
if not exist "%AJAR%" set "AJAR=%SDK%\platforms\android-34\android.jar"
set "KOTLINC=F:\env\kotlin-compiler\kotlinc\bin\kotlinc.bat"
set "KSTDLIB=F:\env\kotlin-compiler\kotlinc\lib\kotlin-stdlib.jar"

if exist "%STAGE%" rd /s /q "%STAGE%"
mkdir "%STAGE%"
xcopy "%PROJ%\src" "%STAGE%\src\" /E /I /Y /Q >nul
xcopy "%PROJ%\tests" "%STAGE%\tests\" /E /I /Y /Q >nul
xcopy "%PROJ%\res" "%STAGE%\res\" /E /I /Y /Q >nul
copy /y "%PROJ%\AndroidManifest.xml" "%STAGE%\AndroidManifest.xml" >nul
set "OUT=%STAGE%\classes"
set "GEN=%STAGE%\gen"
mkdir "%OUT%" "%GEN%"

rem ---- vendor libs: extract classes.jar (same as build.bat) ----
set "LIBS=%PROJ%\libs"
set "LIBX=%STAGE%\libx"
mkdir "%LIBX%"
set "LIBJARS="
for %%f in ("%LIBS%\*.aar") do (
  set "an=%%~nf"
  mkdir "%LIBX%\!an!" 2>nul
  pushd "%LIBX%\!an!" >nul
  jar xf "%%f" classes.jar
  popd >nul
  if exist "%LIBX%\!an!\classes.jar" set "LIBJARS=!LIBJARS!;%LIBX%\!an!\classes.jar"
)
for %%f in ("%LIBS%\*.jar") do (
  echo %%~nf | findstr /i /b "kotlin-stdlib annotations-13" >nul
  if errorlevel 1 set "LIBJARS=!LIBJARS!;%%f"
)
if defined LIBJARS set "LIBJARS=!LIBJARS:~1!"

echo [1/4] aapt2 compile resources (for R class)...
"%BT%\aapt2.exe" compile --dir "%STAGE%\res" -o "%STAGE%\res.zip"
if errorlevel 1 goto :err

echo [2/4] aapt2 link (generate R.java)...
"%BT%\aapt2.exe" link -o "%STAGE%\throwaway.apk" -I "%AJAR%" --manifest "%STAGE%\AndroidManifest.xml" -R "%STAGE%\res.zip" --java "%GEN%" --auto-add-overlay
if errorlevel 1 goto :err

echo [3/4] kotlinc sources + tests...
dir /s /b "%STAGE%\src\*.kt" > "%STAGE%\sources-test.txt"
dir /s /b "%STAGE%\tests\*.kt" >> "%STAGE%\sources-test.txt"
dir /s /b "%GEN%\*.java" > "%STAGE%\sources-r.txt"
for /f "delims=" %%j in (%STAGE%\sources-r.txt) do echo %%j >> "%STAGE%\sources-test.txt"
rem kotlinc can compile mixed kt+java in one pass
call "%KOTLINC%" -J-Xmx3g -classpath "%AJAR%;%KSTDLIB%;%LIBJARS%" -d "%OUT%" -jvm-target 11 -nowarn "@%STAGE%\sources-test.txt"
if errorlevel 1 goto :err

echo [4/4] running tests...
java -cp "%OUT%;%KSTDLIB%;%LIBJARS%;%AJAR%" com.terminalmusic.player.tests.RegressionTestsKt
if errorlevel 1 goto :err
java -cp "%OUT%;%KSTDLIB%;%LIBJARS%;%AJAR%" com.terminalmusic.player.tests.DspGoldenTestsKt "%STAGE%\tests\vectors"
if errorlevel 1 goto :err

echo.
echo ALL TESTS PASS
exit /b 0

:err
echo.
echo *** TESTS FAILED ***
exit /b 1
