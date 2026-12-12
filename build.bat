@echo off
chcp 65001 >nul
echo === بناء SaveGuardian.exe ===
python -m pip install -r requirements.txt pyinstaller || goto :err
python -m unittest discover -s tests || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed --name SaveGuardian --icon assets\icon.ico --add-data "assets\icon.ico;assets" --add-data "docs;docs" --collect-submodules pystray main.py || goto :err
echo.
echo تمام! الملف هنا: dist\SaveGuardian.exe
pause
exit /b 0
:err
echo حصل خطأ، راجع الرسائل اللي فوق.
pause
exit /b 1
