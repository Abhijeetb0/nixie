@echo off
REM ═══════════════════════════════════════════════════════════
REM  Nixie installer - Windows
REM  Usage: double-click install.bat  (ya cmd me chalao)
REM ═══════════════════════════════════════════════════════════
setlocal enabledelayedexpansion
title Nixie Installer

echo.
echo   =====================================
echo    N I X I E   -   installer  (Windows)
echo   =====================================
echo.

REM ── python check ───────────────────────────────────────────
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

REM ── venv + deps ───────────────────────────────────────────────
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

REM ── chromium ────────────────────────────────────────────────
echo [...] Chromium browser download ho raha hai...
python -m playwright install chromium
echo [OK] browser ready

REM ── .env + API key ─────────────────────────────────────────────
if not exist .env (
    copy .env.example .env >nul
    echo [OK] .env banaya
)

findstr /r /c:"^GROQ_API_KEY=.." .env >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    REM NOTE: the whole set /p is quoted so the ")" inside the prompt
    REM cannot break cmd's if-block parsing.
    set /p "APIKEY=Groq API key paste karo (Enter = skip, console.groq.com/keys pe free): "
    if not "!APIKEY!"=="" (
        powershell -NoProfile -Command "(Get-Content .env) -replace '^GROQ_API_KEY=.*', ('GROQ_API_KEY=' + $env:APIKEY) | Set-Content .env"
        echo [OK] key .env me save ho gayi
    ) else (
        echo [!] Baad me .env file me GROQ_API_KEY=... daal dena
    )
)

REM ── desktop shortcut (app icon ke saath) ──────────────────
echo [...] Desktop + Start Menu shortcut bana raha hun...
powershell -NoProfile -Command ^
  "$repo = (Get-Location).Path;" ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$targets = @([Environment]::GetFolderPath('Desktop') + '\Nixie.lnk', [Environment]::GetFolderPath('Programs') + '\Nixie.lnk');" ^
  "foreach ($t in $targets) { $s = $ws.CreateShortcut($t); $s.TargetPath = $repo + '\.venv\Scripts\pythonw.exe'; $s.Arguments = '-m nixie app'; $s.WorkingDirectory = $repo; $s.IconLocation = $repo + '\nixie\assets\icons\nixie-icon.ico'; $s.Description = 'Nixie - Agent OS'; $s.Save() }"
echo [OK] shortcuts ready - Desktop pe "Nixie" milegi (icon ke saath)

REM ── health check ──────────────────────────────────────────────
echo.
call nixie doctor

echo.
echo =======================================
echo  Nixie install ho gayi!
echo.
echo  Start:  Desktop pe Nixie icon double-click karo
echo  Ya:     call .venv\Scripts\activate.bat ^&^& nixie app
echo  Browser mode: nixie start
echo.
pause
