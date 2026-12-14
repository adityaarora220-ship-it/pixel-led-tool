@echo off
REM ---------------------------------------------------------------
REM  Builds dist\PixelLedTool.exe  (needs 64-bit Python 3.10-3.12 on PATH)
REM ---------------------------------------------------------------
setlocal
cd /d "%~dp0"

if not exist .venv (
    python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat || goto :err
python -m pip install --upgrade pip || goto :err
pip install -r requirements.txt pyinstaller || goto :err

REM self-test before packaging
python tests\selftest.py || goto :err

pyinstaller --noconfirm --clean --onefile --windowed --name PixelLedTool ^
    --collect-all shapely --hidden-import ezdxf.acc ^
    --exclude-module matplotlib --exclude-module scipy ^
    --exclude-module PySide6 --exclude-module PyQt5 --exclude-module PyQt6 ^
    app.py || goto :err

echo.
echo  Built: %cd%\dist\PixelLedTool.exe
echo  Tip: if antivirus flags the single-file exe, rebuild with --onedir instead of --onefile.
goto :eof

:err
echo.
echo  BUILD FAILED - see messages above.
exit /b 1
