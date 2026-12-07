@echo off
chcp 65001 >nul
title TrataImagens - Organizador WebP

cd /d "%~dp0"

set "PYW=pythonw"
if exist "venv\Scripts\pythonw.exe" set "PYW=venv\Scripts\pythonw.exe"
if exist ".venv\Scripts\pythonw.exe" set "PYW=.venv\Scripts\pythonw.exe"

start "" "%PYW%" app.py
exit

if errorlevel 1 (
    echo.
    echo Ocorreu um erro ao executar o app. Verifique o Python e o .env.
    pause
)