"""策略一 email alerts (plan/auth/SKILL.md §4.6, §7)."""

from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import select

from market import email_alerts, notify
from market.models import SignalEmail, StrategySignal, User
from tests.test_notify import Prices, bundle, session  # noqa: F401  (fixture)


def add_user(s, name, status="active", email_alerts_on=True, role="member"):
    u = User(
        google_sub=name,
        email=f"{name}@gmail.com",
        name=name,
        role=role,
        status=status,
        created_at=datetime(2026, 1, 1),
        email_alerts=email_alerts_on,
    )
    s.add(u)
    s.commit()
    return u


class Outbox:
    """Fake mailer: records what would be sent; `fail_for` addresses raise."""

    def __init__(self, fail_for=()):
        self.sent: list[tuple[str, str, str, str]] = []
        self.fail_for = set(fail_for)

    @contextmanager
    def __call__(self):
        def deliver(to, subject, text, body_html):
            if to in self.fail_for:
                raise RuntimeError("SMTP said no")
            self.sent.append((to, subject, text, body_html))

        yield deliver

    @property
    def to(self):
        return sorted(t for t, *_ in self.sent)


def run(s, p, box, day=1):
    return email_alerts.send(s, bundle(p), box, datetime(2026, 1, day))


def test_only_active_users_with_email_on_get_one_email(session):
    add_user(session, "alice", role="admin")
    add_user(session, "bob", email_alerts_on=False)
    add_user(session, "carol", status="pending")
    add_user(session, "dave", status="disabled")
    p = Prices().below(200, 3)
    box = Outbox()

    summary = run(session, p, box)

    assert summary == "Email: sent to 1 user(s)"
    assert box.to == ["alice@gmail.com"]  # one email, however many alerts
    to, subject, text, body_html = box.sent[0]
    n_alerts = len(session.scalars(select(StrategySignal)).all())
    assert n_alerts >= 1
    assert subject.startswith("策略一：") and "收盤）" in subject
    assert "S&P 500：跌破 200 日線" in text and "S&amp;P 500：跌破 200 日線" in body_html
    assert "不構成投資建議" in text and "Email 通知" in text
    assert len(session.scalars(select(SignalEmail)).all()) == n_alerts


def test_rerun_sends_nothing_and_newly_approved_user_gets_it(session):
    add_user(session, "alice")
    p = Prices().below(200, 3)
    run(session, p, Outbox())

    box = Outbox()
    assert run(session, p, box).endswith("all sent already")
    assert box.sent == []

    erin = add_user(session, "erin", status="pending")
    erin.status = "active"  # admin approves her the same day
    session.commit()
    box = Outbox()
    run(session, p, box)
    assert box.to == ["erin@gmail.com"]


def test_failure_for_one_user_does_not_stop_others_and_is_retried(session):
    add_user(session, "alice")
    add_user(session, "bob")
    p = Prices().below(200, 3)

    box = Outbox(fail_for={"alice@gmail.com"})
    summary = run(session, p, box)
    assert box.to == ["bob@gmail.com"] and summary == "Email: sent to 1 user(s), 1 failed"
    alice = session.scalar(select(User).where(User.name == "alice"))
    assert session.scalars(select(SignalEmail).where(SignalEmail.user_id == alice.id)).all() == []

    box = Outbox()
    run(session, p, box)  # same day, job re-run
    assert box.to == ["alice@gmail.com"]


def test_smtp_connection_failure_never_raises(session):
    add_user(session, "alice")

    @contextmanager
    def down():
        raise OSError("connection refused")
        yield  # pragma: no cover

    assert email_alerts.send(session, bundle(Prices().below(200, 3)), down) == "Email: failed (OSError)"


def test_quiet_day_and_not_configured(session, monkeypatch):
    add_user(session, "alice")
    box = Outbox()
    assert run(session, Prices(), box) == "Email: nothing new" and box.sent == []

    monkeypatch.setattr(email_alerts, "GMAIL_USER", "")
    assert email_alerts.send(session, bundle(Prices().below(200, 3))).startswith("Email: not configured")


def test_discord_and_email_are_independent(session):
    add_user(session, "alice")
    p = Prices().below(200, 3)
    b = bundle(p)
    discord: list[dict] = []
    notify.record_and_send(session, b, discord.append, "https://discord.example/webhook", datetime(2026, 1, 1))
    session.commit()
    box = Outbox()
    email_alerts.send(session, b, box, datetime(2026, 1, 1))
    assert len(discord) == 1 and box.to == ["alice@gmail.com"]  # Discord already sent: email still goes

    discord.clear()
    notify.record_and_send(session, b, discord.append, "https://discord.example/webhook", datetime(2026, 1, 1))
    assert discord == []  # and email never re-triggers Discord


def test_compose_escapes_and_orders_action_first():
    items = [
        ("SPX", {"level": "soon", "title": "快到了 <b>", "lines": [["說明", "a & b"]]}, "2026-01-02"),
        ("SPX", {"level": "action", "title": "進場", "lines": []}, "2026-01-02"),
    ]
    subject, text, body_html = email_alerts.compose(items)
    assert subject == "策略一：1 個要動作、1 個快觸發（1/2 收盤）"
    assert text.index("進場") < text.index("快到了")
    assert "&lt;b&gt;" in body_html and "a &amp; b" in body_html and "<b>" not in body_html
