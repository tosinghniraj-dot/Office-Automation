"""
Office server — runs the app on the office PC so every PC and phone on the office network can use it.

    python serve.py            start the server (the .bat files call this)
    python serve.py --setup    first-time setup: config.env, database tables, static files
    python serve.py --stop     stop a running server
    python serve.py --status   show whether it is running and the addresses to open
    python serve.py --backup   back up the database now

What it does when started:
  * creates config.env on first run (a random secret key; LAN mode: plain http, any host name)
  * applies database updates (migrate) and prepares static files
  * starts the automation in the background (tasks, due dates, reminders, daily backup — every minute)
  * serves the app with waitress on all network cards, port from config.env (default 8000)
Logs go to logs/server.log. Works on Windows and Linux; nothing here needs administrator rights
(opening the firewall port does: enable_lan_access.bat).
"""
import argparse
import logging
import logging.handlers
import os
import secrets
import signal
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.env"
PIDFILE = BASE / "server.pid"
LOGDIR = BASE / "logs"

DEFAULT_CONFIG = """# Office Automation — settings of THIS office PC. Keep this file private; never share or commit it.
DJANGO_SECRET_KEY={secret}
DJANGO_DEBUG=0
# Office LAN: any address of this PC may be used; plain http, so secure-only cookies are off.
DJANGO_ALLOWED_HOSTS=*
DJANGO_SECURE_COOKIES=0
OFFICE_PORT=8000
# Set to 0 to run the automation from somewhere else (e.g. a second instance must NOT run it twice)
OFFICE_AUTOMATION=1
"""


def ensure_config():
    if not CONFIG.exists():
        CONFIG.write_text(DEFAULT_CONFIG.format(secret=secrets.token_urlsafe(50)), encoding="utf-8")
        print(f"Created {CONFIG.name} with a new secret key.")
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def setup_logging():
    LOGDIR.mkdir(exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(LOGDIR / "server.log", maxBytes=2_000_000, backupCount=5,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("waitress.queue").setLevel(logging.ERROR)


def django_setup():
    ensure_config()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    sys.path.insert(0, str(BASE))
    import django

    django.setup()


def prepare():
    from django.core.management import call_command

    call_command("migrate", interactive=False, verbosity=0)
    call_command("collectstatic", interactive=False, verbosity=0)


def addresses(port):
    from apps.core.views import _lan_addresses

    return [f"http://localhost:{port}/"] + [f"http://{ip}:{port}/" for ip in _lan_addresses()]


def automation_loop(stop):
    from django.db import close_old_connections

    from apps.work import automation

    log = logging.getLogger("automation")
    while not stop.is_set():
        try:
            close_old_connections()
            result = automation.run()
            if result.get("tasks_created") or result.get("reminders_queued") or result.get("backup"):
                log.info("Automation: %s", result)
        except Exception:  # keep the loop alive whatever happens; the error is in the log
            log.exception("Automation run failed")
        finally:
            close_old_connections()
        stop.wait(60)


def running_pid():
    try:
        pid = int(PIDFILE.read_text().strip())
    except (OSError, ValueError):
        return None
    try:
        if os.name == "nt":
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return pid if code.value == 259 else None  # STILL_ACTIVE
        os.kill(pid, 0)
        return pid
    except OSError:
        return None


def stop_server():
    pid = running_pid()
    if not pid:
        print("The server is not running.")
        PIDFILE.unlink(missing_ok=True)
        return 0
    os.kill(pid, signal.SIGTERM)  # on Windows this ends the process
    for _ in range(20):
        if not running_pid():
            break
        time.sleep(0.25)
    PIDFILE.unlink(missing_ok=True)
    print("Server stopped.")
    return 0


def serve():
    django_setup()
    if running_pid():
        print("The server is already running.")
        return 0
    port = int(os.environ.get("OFFICE_PORT", "8000"))
    prepare()
    from config.wsgi import application  # re-applies Django's logging config, so set up the log file after it

    setup_logging()
    log = logging.getLogger("server")
    PIDFILE.write_text(str(os.getpid()))
    stop = threading.Event()
    if os.environ.get("OFFICE_AUTOMATION", "1") == "1":
        threading.Thread(target=automation_loop, args=(stop,), name="automation", daemon=True).start()
    from waitress import serve as waitress_serve

    urls = addresses(port)
    log.info("Office Automation started on %s", ", ".join(urls))
    print("Office Automation is running. Open:", *urls, sep="\n  ")
    try:
        waitress_serve(application, host="0.0.0.0", port=port, threads=8, ident="office", clear_untrusted_proxy_headers=True)
    finally:
        stop.set()
        PIDFILE.unlink(missing_ok=True)
        log.info("Office Automation stopped")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Office Automation server")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--setup", action="store_true")
    g.add_argument("--stop", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--backup", action="store_true")
    a = ap.parse_args()
    if a.stop:
        return stop_server()
    if a.setup:
        django_setup()
        prepare()
        from apps.accounts.models import User

        print("Setup complete." + ("" if User.objects.exists() else " Next: create the Partner login."))
        return 0
    if a.status:
        django_setup()
        port = int(os.environ.get("OFFICE_PORT", "8000"))
        print("Running." if running_pid() else "Not running.", "Addresses:", *addresses(port), sep="\n  ")
        return 0
    if a.backup:
        django_setup()
        from django.utils import timezone

        from apps.core.models import OfficeSettings
        from apps.work.automation import backup_database

        cfg = OfficeSettings.get()
        cfg.last_backup_on = None  # force a fresh copy today
        print("Backup written:", backup_database(timezone.localdate(), cfg))
        return 0
    return serve()


if __name__ == "__main__":
    sys.exit(main())
