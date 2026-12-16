@echo off
title Roast Command - keep this window open during the cook
cd /d "%~dp0"
rem py -3.14 = the main Python install, even if another project's venv is active
py -3.14 -m roastcmd.server --radio --ask-resume --open
echo.
echo Roast Command has stopped.
pause
