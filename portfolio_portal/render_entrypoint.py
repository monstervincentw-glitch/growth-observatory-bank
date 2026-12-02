"""Render starter: never expose portfolio content without a verified Google login.

When the owner hasn't configured the required environment variables, serve a
configuration-only landing page that contains no personal holdings or secrets.
Once configured, securely build a private Streamlit secrets.toml in the
ephemeral container and enable the owner-only app.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
import subprocess
import sys

REQUIRED = [
    "PORTFOLIO_OWNER_EMAIL", "GOOGLE_OIDC_CLIENT_ID",
    "GOOGLE_OIDC_CLIENT_SECRET", "STREAMLIT_COOKIE_SECRET",
    "GOOGLE_SERVICE_ACCOUNT_JSON", "PRIVATE_PORTFOLIO_SHEET_ID",
]
BANK_SHEET_ID = "1I9Alvyhg4UZXi-AdylJN0pjiLHSMzZUleFK0vsXG1K0"


def conf_line(k, v):
    return f"{k} = {json.dumps(str(v), ensure_ascii=False)}"


def _env(name):
    return str(os.environ.get(name, "")).strip()


def create_auth_config():
    missing=[key for key in REQUIRED if not _env(key)]
    if missing:
        return False
    sa=json.loads(_env("GOOGLE_SERVICE_ACCOUNT_JSON"))
    if sa.get("type")!="service_account":
        raise ValueError("Invalid Google service account")
    for field in ("client_email","private_key","token_uri","project_id"):
        if not sa.get(field):
            raise ValueError("Service account missing required field")
    base=os.environ.get("PORTFOLIO_PUBLIC_URL",
                       "https://growth-portfolio-private-v1.onrender.com").strip().rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("Google OIDC redirect must use HTTPS")
    private_id = _env("PRIVATE_PORTFOLIO_SHEET_ID")
    if private_id == BANK_SHEET_ID:
        raise ValueError("Refusing to use the bank research sheet as the private ledger")
    target=Path(".streamlit/secrets.toml")
    target.parent.mkdir(parents=True,exist_ok=True)
    # Safe mode: failure generating secrets means the private app never starts.
    lines=[
        conf_line("owner_email", _env("PORTFOLIO_OWNER_EMAIL")),
        conf_line("private_portfolio_sheet_id", private_id),
        "",
        "[auth]",
        conf_line("redirect_uri",base+"/oauth2callback"),
        conf_line("cookie_secret", _env("STREAMLIT_COOKIE_SECRET")),
        conf_line("client_id", _env("GOOGLE_OIDC_CLIENT_ID")),
        conf_line("client_secret", _env("GOOGLE_OIDC_CLIENT_SECRET")),
        conf_line("server_metadata_url","https://accounts.google.com/.well-known/openid-configuration"),
        "",
        "[google_service_account]",
    ]
    for key,value in sa.items():
        if isinstance(value,str):
            lines.append(conf_line(key,value))
    target.write_text("\n".join(lines)+"\n",encoding="utf-8")
    os.chmod(target,0o600)
    return True


def taipei_slot(now):
    """US research lands in the Taipei morning; TW research lands in the evening."""
    minute = (now.hour, now.minute)
    if minute >= (6, 40) and now.hour < 8:
        return now.date().isoformat() + "-us"
    if minute >= (21, 40) and now.hour < 23:
        return now.date().isoformat() + "-tw"
    return None


def _safe_monitor():
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from monitor_job import run
        run()
    except Exception as exc:
        # Class name only: exception text can contain sheet cells or key fragments.
        print(json.dumps({"result": "monitor_error", "error": exc.__class__.__name__}), flush=True)


def monitor_loop():
    import time
    from zoneinfo import ZoneInfo
    # Do not run a full Sheets scan on every cold start: if the server boots
    # inside a scheduled slot the previous code ran the same monitor twice
    # within seconds, colliding with the owner opening the app.
    time.sleep(20)
    seen = set()
    last_recovery = 0
    zone = ZoneInfo("Asia/Taipei")
    while True:
        if time.monotonic() - last_recovery >= 300:
            try:
                from nav_recovery import run as recover_nav
                print(json.dumps({"nav_recovery": recover_nav()}), flush=True)
            except Exception as exc:
                print(json.dumps({"nav_recovery": "retry_pending", "error": exc.__class__.__name__}), flush=True)
            last_recovery = time.monotonic()
        slot = taipei_slot(datetime.now(zone))
        if slot and slot not in seen:
            _safe_monitor()
            seen.add(slot)
        time.sleep(60)


def streamlit_env():
    env = os.environ.copy()
    portal = str(Path(__file__).resolve().parent)
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = portal if not current else portal + os.pathsep + current
    return env


def main():
    # Background workers also need shared strategy modules from the repo root.
    # The Streamlit subprocess already gets this via `python -m`; this parent
    # starts as a script and otherwise only has portfolio_portal on sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    secure = create_auth_config()
    if secure:
        import threading
        from pipeline_worker import start_pipeline
        start_pipeline()
        threading.Thread(target=monitor_loop, daemon=True).start()
    mode = "app.py" if secure else "setup_landing.py"
    port=os.environ.get("PORT","10000")
    subprocess.run(
        [sys.executable,"-m","streamlit","run",f"portfolio_portal/{mode}",
         "--server.address","0.0.0.0","--server.port",port,
         "--server.headless","true"],
        check=True,
        env=streamlit_env(),
    )


if __name__=="__main__":
    main()
