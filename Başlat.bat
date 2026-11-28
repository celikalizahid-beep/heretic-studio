@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Heretic Studio
echo Heretic Studio baslatiliyor...
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 sunucu.py
  goto :son
)
if exist "%LocalAppData%\Python\pythoncore-3.14-64\python.exe" (
  "%LocalAppData%\Python\pythoncore-3.14-64\python.exe" sunucu.py
  goto :son
)
python sunucu.py
:son
if errorlevel 1 pause
