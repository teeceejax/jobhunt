import smtplib

import pytest

from jobhunt.config import Config, get_config
from jobhunt.notify import dispatch_pending, enqueue_alert


class FakeSMTP:
    starttls_offered = True
    calls: list = []

    def __init__(self, host, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def has_extn(self, name):
        return self.starttls_offered

    def starttls(self, context=None):
        self.calls.append(("starttls",))

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        self.calls.append(("send", msg["To"], msg["From"]))


@pytest.fixture()
def smtp(monkeypatch):
    FakeSMTP.calls = []
    FakeSMTP.starttls_offered = True
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def _queue(db, channel):
    enqueue_alert(db, kind="job_match", subject="Match", body="hello", channel=channel)
    db.commit()


def _status(db):
    db.commit()
    return db.execute("SELECT status FROM alerts").fetchone()["status"]


def _email_config(url="smtp://user:p%40ss@mail.example.test:587"):
    return Config(smtp_url=url, notify_to="me@example.test", notify_from="bot@example.test")


def test_console_dispatch_marks_sent_and_writes_outbox(db, tmp_path):
    cfg = get_config()
    cfg.outbox_dir = str(tmp_path)
    _queue(db, "console")
    assert dispatch_pending(cfg) == 1
    assert dispatch_pending(cfg) == 0
    assert len((tmp_path / "alerts.jsonl").read_text().splitlines()) == 1


def test_email_uses_tls_before_login(db, smtp):
    _queue(db, "email")
    assert dispatch_pending(_email_config()) == 1
    assert smtp.calls == [
        ("starttls",),
        ("login", "user", "p@ss"),
        ("send", "me@example.test", "bot@example.test"),
    ]


def test_email_refuses_to_send_unencrypted(db, smtp):
    smtp.starttls_offered = False
    _queue(db, "email")
    assert dispatch_pending(_email_config()) == 0
    assert smtp.calls == []
    assert _status(db) == "failed"


def test_unconfigured_channel_is_skipped_not_failed(db):
    _queue(db, "email")
    dispatch_pending(Config(smtp_url=""))
    assert _status(db) == "skipped"
