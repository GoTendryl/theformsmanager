@echo off
rem "flutter run" also starts what reads the forms. Everything else goes straight to Flutter.
setlocal
if /i "%~1"=="run" if exist "%~dp0..\.venv\Scripts\python.exe" (
  "%~dp0..\.venv\Scripts\python.exe" "%~dp0flutter_run.py" %*
  exit /b
)
for /f "delims=" %%F in ('where flutter.bat') do if /i not "%%~dpF"=="%~dp0" (
  "%%F" %*
)
echo Flutter is not here. 1>&2
exit /b 1
