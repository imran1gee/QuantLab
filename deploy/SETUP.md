# QuantLab server setup

Two parts. Do **Part A on your Mac first** (about 10 minutes) and make sure login works.
Do Part B on the Surface only after that.

---------------------------------------------------------------------------

## Part A: update and test on your Mac

1. Unzip the update into your QuantLab folder (overwrite when asked).
2. In Terminal:

       cd ~/Desktop/Quant/QuantLab
       source .venv/bin/activate
       pip install cryptography waitress

3. Open your `.env` file and add one line (pick your own phrase):

       QUANTLAB_INVITE_CODE=choose-a-long-class-code

4. Update the database and create your owner login:

       python manage.py migrate
       python manage.py createsuperuser
       python manage.py claim_legacy --user YOUR_USERNAME

   (`claim_legacy` hands your earlier day-trade history to your login. Run it once.)

5. `python manage.py runserver`, open http://127.0.0.1:8000. You must now log in.
   You are the owner: you keep using the keys in `.env`, plus Webull and the Sync button.
6. Test a student: open a private window, go to /register/, use the invite code,
   then add keys on the Account page. Students only ever see their own data.

---------------------------------------------------------------------------

## Part B: the Surface (Windows) server

1. **Install** Python 3.12 (python.org, tick "Add to PATH") and Git.
2. **Copy the project.** Easiest: copy your whole QuantLab folder from the Mac
   (USB drive), including `.env`, `db.sqlite3` and the `data` folder. Do NOT copy `.venv`.
3. In PowerShell inside the folder:

       py -m venv .venv
       .venv\Scripts\activate
       pip install django pandas python-dotenv alpaca-py cryptography waitress tzdata
       pip install webull-openapi-python-sdk

   (If you have a requirements file from the repo, use `pip install -r requirements.txt` plus
   `pip install -r deploy\requirements-server.txt`.)
4. **Keep it awake** (Command Prompt as Administrator):

       powercfg /change standby-timeout-ac 0
       powercfg /change hibernate-timeout-ac 0
       powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
       powercfg /setactive SCHEME_CURRENT

   Keep it plugged in. Settings > Windows Update > Advanced > Active hours: set 8 AM to 10 PM
   so it does not restart during market hours.
5. **Test locally:** double-click `deploy\run_server.bat`. A window stays open. Open
   http://127.0.0.1:8000 on the Surface and log in.
6. **Public link (free, stable address): Tailscale Funnel**
   - Install Tailscale for Windows from tailscale.com/download, sign in (free account).
   - In Command Prompt as Administrator:

         tailscale funnel 8000

     It may ask you to approve Funnel in your browser the first time. It then prints your link,
     like `https://surface.something.ts.net`. Leave that window open
     (newer versions also accept `tailscale funnel --bg 8000` to run in the background).
   - Put the link into `.env`:

         QUANTLAB_HOSTS=surface.something.ts.net
         QUANTLAB_ORIGINS=https://surface.something.ts.net

   - Close and re-run `deploy\run_server.bat`.
   - Open the link on your phone. Share it plus the invite code with students.
   - To switch the public link off: `tailscale funnel reset`.

   Funnel is a free beta with bandwidth limits, fine for 15-30 students. Alternative:
   `cloudflared tunnel --url http://localhost:8000`, but its address changes every time.
7. **Install as an app**
   - iPhone: open the link in Safari > Share > Add to Home Screen.
   - Android: Chrome menu > Install app.
   - Computer: Chrome/Edge address bar > Install icon.
8. **Start automatically after a reboot:** Task Scheduler > Create Basic Task > "At log on" >
   Start a program > `deploy\run_server.bat`. Tailscale starts by itself.

---------------------------------------------------------------------------

## Everyday rules

- The Surface must be on, awake and online from 8:30 AM to 3:00 PM Chicago time for day trading.
- Back up `db.sqlite3` and `data\.fernet_key` now and then. Without `.fernet_key` students'
  saved keys cannot be read (they would just re-enter them).
- Students trade only with their own Alpaca paper keys. Live trading does not exist in this app.
- To remove a student: Admin (/admin/) > Users > untick "Active" or delete.
- Admin pages look unstyled in server mode. That is expected.
