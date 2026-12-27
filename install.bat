@echo off
REM ════════════════════════════════════════════════════════════
REM  Nixie installer - Windows
REM  Usage: double-click install.bat  (ya cmd me chalao)
REM ════════════════════════════════════════════════════════════
setlocal enabledelayedexpansion
title Nixie Installer

echo.
echo   =====================================
echo    N I X I E   -   installer  (Windows)
echo   =====================================
echo.

REM ── python check ──────────────────────────────────────────
where py >nul 2>nul
if %errorlevel% neq 0 (
    where python >nul 2>nul
    if %errorlevel% neq 0 (
        echo [X] Python nahi mila.
        echo     https://www.python.org/downloads/ se install karo
        echo     IMPORTANT: "Add python.exe to PATH" CHECK karna mat bhoolna!
        pause
        exit /b 1
    )
    set PYCMD=python
) else (
    set PYCMD=py
)

echo [OK] Python found:
%PYCMD% --version

REM ── venv + deps ───────────────────────────────────────────
if not exist .venv (
    echo [...] virtual environment bana raha hun...
    %PYCMD% -m venv .venv
)

call .venv\Scripts\activate.bat

echo [...] dependencies install ho rahi hain (2-5 minute)...
python -m pip install --upgrade pip wheel --quiet
pip install -r requirements.txt --quiet
pip install -e . --quiet
echo [OK] dependencies ready

REM ── chromium ──────────────────────────────────────────────
echo [...] Chromium browser download ho raha hai...
python -m playwright install chromium
echo [OK] browser ready

REM ── .env + API key ────────────────────────────────────────
if not exist .env (
    copy .env.example .env >nul
    echo [OK] .env banaya
)

findstr /r /c:"^GROQ_API_KEY=.." .env >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    set /p APIKEY=Groq API key paste karo (Enter = skip, console.groq.com/keys pe free):
    if not "!APIKEY!"=="" (
        powershell -Command "(Get-Content .env) -replace '^GROQ_API_KEY=.*', 'GROQ_API_KEY=!APIKEY!' | Set-Content .env"
        echo [OK] key .env me save ho gayi
    ) else (
        echo [!] Baad me .env file me GROQ_API_KEY=... daal dena
    )
)

REM ── health check ───────────────────────────────────────────
echo.
call nixie doctor

echo.
echo =======================================
echo  Nixie install ho gayi!
echo.
echo  Start:  double-click  run.bat
echo  Ya:     call .venv\Scripts\activate.bat ^&^& nixie start
echo.
pause
