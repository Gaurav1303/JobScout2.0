"""Email & schedule: SMTP settings, recipient, and when the search runs."""

from datetime import time

import streamlit as st

from jobscout.notify.email import EmailError, send_test_email, smtp_password
from jobscout.scheduler import ScoutScheduler, daily, describe, every_hours, validate, weekdays
from jobscout.settings import SmtpSettings
from jobscout.ui.common import app, current_search, env_status, save_secret, store_search, store_settings

st.title("Email & schedule")
ctx = app()
smtp = ctx.settings.smtp
search = current_search(ctx)

st.subheader("Email server (SMTP)")
st.caption("Any SMTP server works. For Gmail: smtp.gmail.com, port 587, STARTTLS, and an "
           "[app password](https://support.google.com/accounts/answer/185833) (needs 2-step verification).")
left, middle, right = st.columns([3, 1, 2])
host = left.text_input("Server", smtp.host, placeholder="smtp.gmail.com")
port = middle.number_input("Port", 1, 65535, smtp.port)
SECURITY = ["starttls", "ssl", "none"]
security = right.selectbox("Security", SECURITY, index=SECURITY.index(smtp.security),
                           format_func={"starttls": "STARTTLS (587)", "ssl": "SSL/TLS (465)", "none": "None (local test server)"}.get)
left, right = st.columns(2)
username = left.text_input("Username", smtp.username, placeholder="you@gmail.com")
sender = right.text_input("From address", smtp.sender, placeholder="Defaults to the username")
password_env = st.text_input("Password variable", smtp.password_env,
                             help="The environment variable holding the password (in .env). Never stored in config.yaml or the database.")
st.caption("Password: " + env_status(password_env))
with st.expander("Save the password to ~/.jobscout/.env"):
    password = st.text_input("SMTP password or app password", type="password")
    if st.button("Save password", disabled=not (password and password_env)):
        st.success(f"Saved {password_env} to {save_secret(password_env, password)} (readable only by you).")

new_smtp = SmtpSettings(host=host.strip(), port=int(port), security=security, username=username.strip(),
                        sender=sender.strip(), password_env=password_env.strip() or "JOBSCOUT_SMTP_PASSWORD")
left, right = st.columns(2)
if left.button("Save email settings", type="primary", width="stretch"):
    store_settings(ctx, ctx.settings.model_copy(update={"smtp": new_smtp}))
test_to = st.session_state.get("test_to") or search.email_to or username
if right.button("Send test email", width="stretch", disabled=not new_smtp.configured):
    try:
        with st.spinner(f"Sending to {test_to}..."):
            send_test_email(new_smtp, test_to, password=smtp_password(new_smtp))
    except EmailError as exc:
        st.error(str(exc))
    else:
        st.success(f"Sent a test email to {test_to}.")

st.divider()
st.subheader(f"Digest for “{search.name}”")
email_to = st.text_input("Send the digest to", search.email_to, placeholder="you@example.com",
                         help="Several addresses: separate with commas.", key="test_to")
email_on_empty = st.toggle("Email me on days with nothing new, with the reasons", search.email_on_empty)

KINDS = ["Off", "Every day", "Weekdays", "Every few hours", "Custom (cron)"]
cron = search.schedule.strip()
fields = cron.split()
if not cron:
    kind = "Off"
elif describe(cron).startswith("every day"):
    kind = "Every day"
elif describe(cron).startswith("weekdays"):
    kind = "Weekdays"
elif describe(cron).startswith("every ") and describe(cron).endswith("hours"):
    kind = "Every few hours"
else:
    kind = "Custom (cron)"
left, right = st.columns(2)
choice = left.selectbox("Send", KINDS, index=KINDS.index(kind))
new_cron = ""
if choice in ("Every day", "Weekdays"):
    hour = int(fields[1]) if kind in ("Every day", "Weekdays") else 8
    minute = int(fields[0]) if kind in ("Every day", "Weekdays") else 45
    at = right.time_input("At", value=time(hour, minute), step=300)
    new_cron = (daily if choice == "Every day" else weekdays)(at.hour, at.minute)
elif choice == "Every few hours":
    hours = right.number_input("Every", 1, 23, int(fields[1][2:]) if kind == choice else 6, help="hours")
    new_cron = every_hours(int(hours))
elif choice == "Custom (cron)":
    new_cron = right.text_input("Cron (minute hour day month weekday)", cron or "45 8 * * 1-5").strip()
problem = validate(new_cron) if new_cron else None
if problem:
    st.error(f"That schedule doesn't work: {problem}")
elif new_cron:
    tz = ctx.settings.timezone or "this computer's time zone"
    st.caption(f"Runs {describe(new_cron)} ({tz}).")

if st.button("Save digest settings", type="primary", disabled=bool(problem)):
    store_search(ctx, search.model_copy(update={"email_to": email_to.strip(), "email_on_empty": email_on_empty,
                                                "schedule": new_cron}), "Digest settings saved")
    st.rerun()

st.info("Scheduled emails need the scheduler running: keep `jobscout schedule` open in a terminal "
        "(or add `jobscout run` to your system's cron). Streamlit only runs while this page is open.")
upcoming = ScoutScheduler(ctx).upcoming()
if upcoming:
    st.caption("Next runs: " + " · ".join(f"{sid}: {when:%a %d %b %H:%M %Z}" for sid, when in upcoming if when))
