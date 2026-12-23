@echo off
setlocal EnableExtensions DisableDelayedExpansion
title CreativeLab - Stage One LIVE - Paid Qwen Image 3.0
call "%~dp0Start_Local.bat" --local-only --stage-one-live --port 8919 --admin-port 8920
exit /b %errorlevel%
