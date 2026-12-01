@echo off
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
    if exist "%USERPROFILE%\.local\bin\uv.exe" (
        set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    ) else (
        echo No se encontro uv. Instalalo con:
        echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
        pause
        exit /b 1
    )
)

echo Verificando dependencias (uv sync)...
uv sync --frozen
if errorlevel 1 (
    echo.
    echo ERROR: no se pudieron instalar las librerias. Copia este texto y enviaselo a Claude.
    pause
    exit /b 1
)

set "PY=%~dp0.venv\Scripts\python.exe"

start "Tablero principal (8501)" cmd /k ""%PY%" -m streamlit run "%~dp0Tablero Principal\app.py" --server.port 8501 --server.headless true"
start "Tablero Docentes y Pensum (8502)" cmd /k ""%PY%" -m streamlit run "%~dp0Tablero Docentes y Pensum\app.py" --server.port 8502 --server.headless true"

echo Esperando a que arranquen los servidores...
timeout /t 10 /nobreak >nul
start "" http://localhost:8501
start "" http://localhost:8502
