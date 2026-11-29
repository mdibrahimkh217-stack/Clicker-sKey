@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt || goto :err
python clickerskey.py --make-ico clickerskey.ico || goto :err
python -m PyInstaller --noconfirm --windowed --name ClickersKey --icon clickerskey.ico --collect-all uiautomation --hidden-import comtypes.client clickerskey.py || goto :err
where iscc >nul 2>nul && iscc installer.iss
echo Done: dist\ClickersKey\ClickersKey.exe  (and Output\ClickersKey-Setup.exe if Inno Setup is installed)
exit /b 0
:err
echo Build failed
exit /b 1
