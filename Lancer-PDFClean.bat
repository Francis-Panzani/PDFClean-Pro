@echo off
setlocal
set "TEMP=G:\temp\CodexDesktop"
set "TMP=G:\temp\CodexDesktop"
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
set "PDFCLEAN_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PDFCLEAN_PYTHON%" set "PDFCLEAN_PYTHON=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PDFCLEAN_PYTHON%" (
    echo Environnement Python introuvable dans ce dossier ou son dossier parent.
    pause
    exit /b 1
)
"%PDFCLEAN_PYTHON%" -B -c "import importlib.util, subprocess, sys; sys.exit(subprocess.call([sys._base_executable if importlib.util.find_spec('pypdf') is None else sys.executable, '-B', '-m', 'pdfclean.gui']))"
if errorlevel 1 pause
