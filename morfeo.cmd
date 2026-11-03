@echo off
rem MORFEO with only Docker (Windows): see morfeo.ps1. This wrapper works whatever the PowerShell execution policy is.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0morfeo.ps1" %*
exit /b %ERRORLEVEL%
