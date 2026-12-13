@echo off
rem Local Windows build: needs 32-bit Python 3.10+ (py -3-32) and Inno Setup 6 (optional, for the installer).
cd /d "%~dp0\.."
py -3-32 -m pip install --upgrade pyinstaller -r requirements.txt || goto :err
py -3-32 -m PyInstaller --noconfirm --clean packaging\minivci_reader.spec || goto :err
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
  "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" /DAppVersion=dev packaging\installer.iss || goto :err
) else (
  echo Inno Setup not found - skipping installer. The app is in dist\MiniVCI Simple Reader\
)
echo Done.
pause
exit /b 0
:err
echo Build failed.
pause
exit /b 1
