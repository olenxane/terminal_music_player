@echo off
setlocal enabledelayedexpansion
rem ============================================================
rem Terminal Music Player - Android Kotlin manual build
rem Stages sources to an ASCII path (aapt2 cannot open CJK paths)
rem ============================================================

set "PROJ=%~dp0.."
set "STAGE=F:\env\tmp_tplayer_build"
set "SDK=F:\env\android-sdk"
set "BT=%SDK%\build-tools\35.0.0"
rem 35.0.0 未随附 zipalign（本机环境缺失），回退 34.0.0
set "ZIPALIGN=%BT%\zipalign.exe"
if not exist "%ZIPALIGN%" set "ZIPALIGN=%SDK%\build-tools\34.0.0\zipalign.exe"
set "AJAR=%SDK%\platforms\android-35\android.jar"
if not exist "%AJAR%" set "AJAR=%SDK%\platforms\android-34\android.jar"
set "KOTLINC=F:\env\kotlin-compiler\kotlinc\bin\kotlinc.bat"
set "KSTDLIB=F:\env\kotlin-compiler\kotlinc\lib\kotlin-stdlib.jar"
set "PY=python"
if not "%MIMO_PYTHON%"=="" set "PY=%MIMO_PYTHON%"

if not exist "%AJAR%" (
  echo android.jar not found: %AJAR%
  exit /b 1
)
if not exist "%KOTLINC%" (
  echo kotlinc not found: %KOTLINC%
  exit /b 1
)

echo [0] staging project to ASCII path...
if exist "%STAGE%" rd /s /q "%STAGE%"
mkdir "%STAGE%"
xcopy "%PROJ%\src" "%STAGE%\src\" /E /I /Y /Q >nul
xcopy "%PROJ%\res" "%STAGE%\res\" /E /I /Y /Q >nul
xcopy "%PROJ%\assets" "%STAGE%\assets\" /E /I /Y /Q >nul
copy /y "%PROJ%\AndroidManifest.xml" "%STAGE%\AndroidManifest.xml" >nul
mkdir "%STAGE%\build" "%STAGE%\build\gen" "%STAGE%\build\obj" "%STAGE%\build\kt" "%STAGE%\build\dex"

rem ---- vendor libs（media3/guava 等，tools/fetch_media3.py 下载）----
rem AAR 需要拆包：classes.jar 进编译/打 dex 的 classpath，res/ 参与 aapt2 链接。
rem kotlin-stdlib 由编译器自带版本提供，vendor 副本仅用于参照不进 dex。
set "LIBS=%PROJ%\libs"
set "LIBX=%STAGE%\build\libx"
mkdir "%LIBX%"
rem 两种形态：kotlinc 用分号分隔的单个 classpath 参数；d8 用空格分隔的独立参数
set "LIBJARS="
set "LIBJARS_D8="
set "LIBRES_DIRS="
for %%f in ("%LIBS%\*.aar") do (
  set "an=%%~nf"
  mkdir "%LIBX%\!an!" 2>nul
  pushd "%LIBX%\!an!" >nul
  jar xf "%%f" classes.jar
  if exist res jar xf "%%f" res
  popd >nul
  if exist "%LIBX%\!an!\classes.jar" (
    set "LIBJARS=!LIBJARS!;%LIBX%\!an!\classes.jar"
    set "LIBJARS_D8=!LIBJARS_D8! "%LIBX%\!an!\classes.jar""
  )
  if exist "%LIBX%\!an!\res\values" set "LIBRES_DIRS=!LIBRES_DIRS! !an!"
)
for %%f in ("%LIBS%\*.jar") do (
  echo %%~nf | findstr /i /b "kotlin-stdlib annotations-13" >nul
  if errorlevel 1 (
    set "LIBJARS=!LIBJARS!;%%f"
    set "LIBJARS_D8=!LIBJARS_D8! "%%f""
  )
)
rem 去掉开头分号
if defined LIBJARS set "LIBJARS=!LIBJARS:~1!"
if not exist "%STAGE%\res\mipmap-nodpi\ic_launcher.png" (
  echo generating icon...
  "%PY%" "%PROJ%\tools\gen_icon.py"
  xcopy "%PROJ%\res\mipmap-nodpi" "%STAGE%\res\mipmap-nodpi\" /E /I /Y /Q >nul
)

set "S=%STAGE%"
set "OUT=%S%\build"

echo [1/7] aapt2 compile resources...
"%BT%\aapt2.exe" compile --dir "%S%\res" -o "%OUT%\res.zip"
if errorlevel 1 goto :err
rem 库资源（AAR 拆出的 res/）各自编译成独立 zip，链接时作为依赖输入
set "LIBRES_ZIPS="
for %%d in (%LIBRES_DIRS%) do (
  "%BT%\aapt2.exe" compile --dir "%LIBX%\%%d\res" -o "%OUT%\res-%%d.zip"
  if errorlevel 1 goto :err
  set "LIBRES_ZIPS=!LIBRES_ZIPS! -R %OUT%\res-%%d.zip"
)

echo [2/7] aapt2 link base.apk and R.java...
"%BT%\aapt2.exe" link -o "%OUT%\base.apk" -I "%AJAR%" --manifest "%S%\AndroidManifest.xml" -R "%OUT%\res.zip"!LIBRES_ZIPS! -A "%S%\assets" --java "%OUT%\gen" --auto-add-overlay
if errorlevel 1 goto :err

echo [3/7] javac R.java...
dir /s /b "%OUT%\gen\*.java" > "%OUT%\sources-r.txt"
javac --release 11 -encoding UTF-8 -Xlint:-options -classpath "%AJAR%" -d "%OUT%\obj" @"%OUT%\sources-r.txt"
if errorlevel 1 goto :err

echo [4/7] kotlinc sources...
dir /s /b "%S%\src\*.kt" > "%OUT%\sources-kt.txt"
call "%KOTLINC%" -J-Xmx3g -classpath "%AJAR%;%OUT%\obj;%KSTDLIB%;%LIBJARS%" -d "%OUT%\kt" -jvm-target 11 -nowarn "@%OUT%\sources-kt.txt"
if errorlevel 1 goto :err

echo [5/7] d8 to DEX...
jar cf "%OUT%\classes-kt.jar" -C "%OUT%\kt" .
jar cf "%OUT%\classes-obj.jar" -C "%OUT%\obj" .
call "%BT%\d8.bat" --release --lib "%AJAR%" --min-api 26 --output "%OUT%\dex" "%OUT%\classes-kt.jar" "%OUT%\classes-obj.jar" "%KSTDLIB%" !LIBJARS_D8!
if errorlevel 1 goto :err

echo [6/7] merge dex and zipalign...
copy /y "%OUT%\base.apk" "%OUT%\unsigned.apk" >nul
rem media3+guava 方法数超 65536 时会产出 classes2.dex/classes3.dex，全部并入（min-api 26 原生 multi-dex）
"%PY%" -c "import zipfile,sys,glob,os; z=zipfile.ZipFile(sys.argv[1],'a',zipfile.ZIP_DEFLATED); fs=sorted(glob.glob(os.path.join(sys.argv[2],'classes*.dex'))); [z.write(f,os.path.basename(f)) for f in fs]; z.close(); print('dex merged:',len(fs),'files')" "%OUT%\unsigned.apk" "%OUT%\dex"
if errorlevel 1 goto :err
rem zipalign 对 Android 7+ 仅为性能优化非安装必需；本机 zipalign.exe 损坏时降级跳过
"%ZIPALIGN%" -f 4 "%OUT%\unsigned.apk" "%OUT%\aligned.apk" 2>nul
if errorlevel 1 (
  echo WARN: zipalign 不可用，未对齐直接签名（不影响安装）
  copy /y "%OUT%\unsigned.apk" "%OUT%\aligned.apk" >nul
)

echo [7/7] signing...
if not exist "%S%\keystore" mkdir "%S%\keystore"
if not exist "%PROJ%\keystore\debug.keystore" (
  if not exist "%PROJ%\keystore" mkdir "%PROJ%\keystore"
  if exist "F:\env\debug.keystore" (
    copy /y "F:\env\debug.keystore" "%PROJ%\keystore\debug.keystore" >nul
    copy /y "F:\env\debug.keystore" "%S%\keystore\debug.keystore" >nul
  ) else (
    keytool -genkeypair -keystore "%S%\keystore\debug.keystore" -alias androiddebugkey -storepass android -keypass android -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Android Debug,O=Android,C=US"
    if errorlevel 1 goto :err
    copy /y "%S%\keystore\debug.keystore" "%PROJ%\keystore\debug.keystore" >nul
  )
) else (
  copy /y "%PROJ%\keystore\debug.keystore" "%S%\keystore\debug.keystore" >nul
)

call "%BT%\apksigner.bat" sign --ks "%S%\keystore\debug.keystore" --ks-pass pass:android --key-pass pass:android --out "%OUT%\TerminalMusicPlayer-v1.0.apk" "%OUT%\aligned.apk"
if errorlevel 1 goto :err

call "%BT%\apksigner.bat" verify "%OUT%\TerminalMusicPlayer-v1.0.apk"
if errorlevel 1 goto :err

if not exist "%PROJ%\dist" mkdir "%PROJ%\dist"
copy /y "%OUT%\TerminalMusicPlayer-v1.0.apk" "%PROJ%\dist\TerminalMusicPlayer-v1.0.apk" >nul
echo.
echo BUILD OK: "%PROJ%\dist\TerminalMusicPlayer-v1.0.apk"
exit /b 0

:err
echo.
echo *** BUILD FAILED ***
exit /b 1
