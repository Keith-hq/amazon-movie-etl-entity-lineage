@echo off
"%~dp0..\.venv\Scripts\python.exe" "%~dp0..\scripts\start_annotation_site.py" --open
if errorlevel 1 pause
