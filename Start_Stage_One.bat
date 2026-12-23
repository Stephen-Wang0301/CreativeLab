@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "CREATIVELAB_LIVE=0"
call "%~dp0Start_Local.bat" --local-only --quick --stage-one --data "%~dp0.runtime\stage-one" --port 8915 --admin-port 8916
exit /b %errorlevel%
