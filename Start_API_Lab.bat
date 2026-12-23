@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0Start_Local.bat" --local-only --api-lab --port 8917 --admin-port 8918
exit /b %errorlevel%
