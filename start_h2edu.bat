@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0scripts\start_h2edu_stack.ps1"
echo Da kich hoat H2Edu Stack (Backend :8000, Frontend :3000, Worker, Repairer, Gatekeeper).
echo Log chi tiet tai: logs\stack_autostart.log

