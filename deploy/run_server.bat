@echo off
rem Starts QuantLab as a server on Windows. Double-click, or run at log-on.
cd /d "%~dp0.."
call .venv\Scripts\activate.bat

set QUANTLAB_DEBUG=0
set QUANTLAB_AUTOSTART=1
set QUANTLAB_HTTPS=1

python manage.py migrate --noinput
rem Listens on this computer only (127.0.0.1). The tunnel is the only way in.
python -m waitress --listen=127.0.0.1:8000 --threads=8 config.wsgi:application
pause
