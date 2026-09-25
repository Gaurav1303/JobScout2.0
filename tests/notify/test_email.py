import pytest

from jobscout.notify.digest import Digest
from jobscout.notify.email import EmailError, SmtpSender, build_message, send_test_email
from jobscout.settings import SmtpSettings
from tests.conftest import free_port

DIGEST = Digest(subject="JobScout: 2 new matches (last 24h) — 2026-09-25", html="<p>Hi <b>there</b></p>", text="Hi there",
                shown=2, total=2)


def settings_for(controller, **kw) -> SmtpSettings:
    return SmtpSettings(host=controller.hostname, port=controller.port, security="none", **kw)


def test_sends_html_and_text_to_several_recipients(smtp_server, monkeypatch):
    controller, inbox = smtp_server
    monkeypatch.setenv("JOBSCOUT_SMTP_PASSWORD", "app-password")
    SmtpSender(settings_for(controller, username="me@example.com")).send(DIGEST, "a@example.com; b@example.com")
    [(sender, recipients, message)] = inbox.messages
    assert sender == "me@example.com" and recipients == ["a@example.com", "b@example.com"]
    assert message["Subject"] == DIGEST.subject
    assert message.get_body(("plain",)).get_content().strip() == "Hi there"
    assert "<b>there</b>" in message.get_body(("html",)).get_content()


def test_wrong_password_explains_app_passwords(smtp_server):
    controller, _ = smtp_server
    with pytest.raises(EmailError, match="app password"):
        SmtpSender(settings_for(controller, username="me@example.com"), password="wrong").send(DIGEST, "a@example.com")


def test_test_email(smtp_server):
    controller, inbox = smtp_server
    send_test_email(settings_for(controller, sender="bot@example.com"), "me@example.com", password="")
    assert inbox.messages[0][2]["Subject"] == "JobScout: test email"


def test_unreachable_server_and_missing_settings():
    with pytest.raises(EmailError, match="couldn't send via 127.0.0.1"):
        SmtpSender(SmtpSettings(host="127.0.0.1", port=free_port(), security="none", sender="x@example.com"),
                   password="").send(DIGEST, "a@example.com")
    with pytest.raises(EmailError, match="isn't set up"):
        SmtpSender(SmtpSettings(), password="").send(DIGEST, "a@example.com")
    with pytest.raises(EmailError, match="no recipient"):
        SmtpSender(SmtpSettings(host="h", sender="x@example.com"), password="").send(DIGEST, " ; ")


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.calls = [("connect", host, port, "ssl" if context is not None else "plain")]
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        self.calls.append(("ehlo",))

    def starttls(self, context=None):
        self.calls.append(("starttls",))

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, message):
        self.calls.append(("send", message["To"]))


@pytest.mark.parametrize("security,expected", [
    ("starttls", [("connect", "smtp.gmail.com", 587, "plain"), ("ehlo",), ("starttls",), ("ehlo",),
                  ("login", "me@gmail.com", "pw"), ("send", "you@example.com")]),
    ("ssl", [("connect", "smtp.gmail.com", 465, "ssl"), ("ehlo",), ("login", "me@gmail.com", "pw"), ("send", "you@example.com")]),
])
def test_starttls_and_ssl(monkeypatch, security, expected):
    FakeSMTP.instances.clear()
    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    port = 587 if security == "starttls" else 465
    settings = SmtpSettings(host="smtp.gmail.com", port=port, security=security, username="me@gmail.com")
    SmtpSender(settings, password="pw").send(DIGEST, "you@example.com")
    assert FakeSMTP.instances[0].calls == expected


def test_message_headers():
    message = build_message(DIGEST, sender="bot@example.com", to="me@example.com")
    assert message["From"] == "bot@example.com" and message["Message-ID"].endswith("@example.com>")
    assert message.is_multipart()
