"""Send the digest over SMTP (STARTTLS on 587, SSL on 465, or plain for local test servers).

The password comes from the environment variable named in the settings
(``.env``), or the OS keyring - never from config.yaml or the database.
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from ..settings import SmtpSettings
from .digest import Digest

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "jobscout-smtp"


class EmailError(RuntimeError):
    """The email couldn't be sent; the message says why in plain words."""


def smtp_password(settings: SmtpSettings) -> str:
    password = os.environ.get(settings.password_env, "")
    if password:
        return password
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, settings.username or settings.from_address) or ""
    except Exception:  # noqa: BLE001 - no keyring backend on this machine
        return ""


def store_password_in_keyring(settings: SmtpSettings, password: str) -> None:
    import keyring

    keyring.set_password(KEYRING_SERVICE, settings.username or settings.from_address, password)


def build_message(digest: Digest, *, sender: str, to: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = digest.subject
    message["From"] = sender
    message["To"] = to
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    message.set_content(digest.text)
    message.add_alternative(digest.html, subtype="html")
    return message


class SmtpSender:
    def __init__(self, settings: SmtpSettings, password: str | None = None, *, timeout: float = 30.0) -> None:
        self.settings = settings
        self.password = smtp_password(settings) if password is None else password
        self.timeout = timeout

    def send(self, digest: Digest, to: str) -> None:
        s = self.settings
        if not s.configured:
            raise EmailError("email isn't set up - add your SMTP server in the Email settings")
        recipients = [addr.strip() for addr in to.replace(";", ",").split(",") if addr.strip()]
        if not recipients:
            raise EmailError("no recipient address")
        message = build_message(digest, sender=s.from_address, to=", ".join(recipients))
        try:
            if s.security == "ssl":
                client = smtplib.SMTP_SSL(s.host, s.port, timeout=self.timeout, context=ssl.create_default_context())
            else:
                client = smtplib.SMTP(s.host, s.port, timeout=self.timeout)
            with client:
                client.ehlo()
                if s.security == "starttls":
                    client.starttls(context=ssl.create_default_context())
                    client.ehlo()
                if s.username and self.password:
                    client.login(s.username, self.password)
                client.send_message(message)
        except smtplib.SMTPAuthenticationError as exc:
            raise EmailError(
                "the SMTP server rejected the username/password - for Gmail, use an app password "
                "(https://support.google.com/accounts/answer/185833)"
            ) from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailError(f"couldn't send via {s.host}:{s.port}: {exc}") from exc
        logger.info("sent %r to %s", digest.subject, ", ".join(recipients))


def sender_from_settings(settings: SmtpSettings) -> SmtpSender | None:
    return SmtpSender(settings) if settings.configured else None


def send_test_email(settings: SmtpSettings, to: str, *, password: str | None = None) -> None:
    """The "Send test email" button: proves host, port, security and login in one go."""
    digest = Digest(
        subject="JobScout: test email",
        html="<p>This is a test from <strong>JobScout</strong>. Your email settings work.</p>",
        text="This is a test from JobScout. Your email settings work.",
        shown=0,
        total=0,
    )
    SmtpSender(settings, password).send(digest, to)
