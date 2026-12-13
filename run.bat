@echo off
rem Run from source (needs Python 3.10+ and: py -m pip install -r requirements.txt)
cd /d "%~dp0"
py -3-32 -c "pass" >nul 2>&1
if %errorlevel%==0 (py -3-32 src\obdread_gui.py) else (py src\obdread_gui.py)
if not %errorlevel%==0 pause
