"""策略一 alerts by email to every approved user (plan/auth/SKILL.md §4.6).

Run by the daily job right after the Discord step. Same "new alert" rule as Discord
(`notify.new_alerts`). Each user gets at most one email per run, holding every new alert they
have not been sent yet; `signal_emails` remembers what went to whom, so a re-run the same day
only sends what did not go out. One user failing never stops the others, Discord or the job.

    uv run python -m market.email_alerts --dry-run           # who would get what; sends nothing
    uv run python -m market.email_alerts --test you@gmail.com  # send one test email
"""

import argparse
import html
import logging
import smtplib
import ssl
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formataddr

from sqlalchemy import select
from sqlalchemy.orm import Session

from market import notify, strategy_service
from market.config import GMAIL_APP_PASSWORD, GMAIL_USER, MAIL_FROM_NAME, SITE_URL, TARGETS
from market.models import SignalEmail, User
from market.store import DataStore

log = logging.getLogger("market.email_alerts")

SMTP_HOST = "smtp.gmail.com"

# send(to, subject, text, html)
Send = Callable[[str, str, str, str], None]
Mailer = Callable[[], AbstractContextManager[Send]]  # opens a connection, yields `send`


def configured() -> bool:
    return bool(GMAIL_USER and GMAIL_APP_PASSWORD)


@contextmanager
def gmail() -> Iterator[Send]:
    """One SMTP connection for the whole run: STARTTLS on 587, falling back to SSL on 465."""
    ctx = ssl.create_default_context()
    try:
        smtp: smtplib.SMTP = smtplib.SMTP(SMTP_HOST, 587, timeout=30)
        smtp.starttls(context=ctx)
    except OSError as e:
        log.warning("SMTP 587 failed (%s), trying 465", e.__class__.__name__)
        smtp = smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=30, context=ctx)
    try:
        smtp.login(GMAIL_USER, GMAIL_APP_PASSWORD)

        def send(to: str, subject: str, text: str, body_html: str) -> None:
            msg = EmailMessage()
            msg["From"] = formataddr((MAIL_FROM_NAME, GMAIL_USER))
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(text)
            msg.add_alternative(body_html, subtype="html")
            smtp.send_message(msg)

        yield send
    finally:
        try:
            smtp.quit()
        except smtplib.SMTPException:
            pass


def recipients(session: Session) -> list[User]:
    """Approved users who have not turned email off."""
    return list(
        session.scalars(
            select(User).where(User.status == "active", User.email_alerts.is_(True)).order_by(User.id)
        )
    )


def _md(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.month}/{d.day}"


def compose(items: list[tuple[str, dict, str]]) -> tuple[str, str, str]:
    """(subject, plain text, html) for one user's new alerts; 🔴 first."""
    items = sorted(items, key=lambda x: (x[1]["level"] != "action", x[0]))
    actions = sum(a["level"] == "action" for _, a, _ in items)
    soon = len(items) - actions
    day = max(d for _, _, d in items)
    counts = "、".join(p for p in (f"{actions} 個要動作" if actions else "", f"{soon} 個快觸發" if soon else "") if p)
    subject = f"策略一：{counts}（{_md(day)} 收盤）"

    text_parts, html_parts = [], []
    for tid, a, d in items:
        name = TARGETS.get(tid, {}).get("name", tid)
        title = f"{notify.LEVEL_ICON[a['level']]} {name}：{a['title']}"
        url = f"{SITE_URL}/index/{tid}" if SITE_URL else ""
        lines = a.get("lines") or []
        text_parts.append(
            "\n".join([title + f"（{d} 收盤）", *[f"  {label}：{t}" for label, t in lines], *([f"  {url}"] if url else [])])
        )
        h_title = html.escape(title)
        if url:
            h_title = f'<a href="{html.escape(url)}" style="color:inherit">{h_title}</a>'
        rows = "".join(
            f'<tr><td style="padding:2px 12px 2px 0;color:#52514e;white-space:nowrap;vertical-align:top">'
            f"{html.escape(label)}</td><td style=\"padding:2px 0\">{html.escape(t)}</td></tr>"
            for label, t in lines
        )
        html_parts.append(
            f'<div style="margin:0 0 18px"><div style="font-weight:600;font-size:15px">{h_title}</div>'
            f'<div style="color:#898781;font-size:12px">{html.escape(d)} 收盤</div>'
            f'<table style="font-size:14px;margin-top:4px;border-collapse:collapse">{rows}</table></div>'
        )

    site = SITE_URL or "網站"
    footer_text = f"{strategy_service.DISCLAIMER}\n不想收信？到 {site} 右上角關掉「Email 通知」。"
    text = f"{subject}\n\n" + "\n\n".join(text_parts) + f"\n\n—\n{footer_text}\n"
    link = f'<a href="{html.escape(SITE_URL)}">{html.escape(SITE_URL)}</a>' if SITE_URL else "網站"
    body_html = (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',sans-serif;color:#0b0b0b;max-width:600px">'
        f'<h2 style="font-size:18px;margin:0 0 16px">{html.escape(subject)}</h2>'
        + "".join(html_parts)
        + '<hr style="border:0;border-top:1px solid #e1e0d9;margin:20px 0 10px">'
        f'<div style="color:#898781;font-size:12px">{html.escape(strategy_service.DISCLAIMER)}<br>'
        f"不想收信？到 {link} 右上角關掉「Email 通知」。</div></div>"
    )
    return subject, text, body_html


def send(
    session: Session,
    bundle: dict | None = None,
    mailer: Mailer | None = None,
    now: datetime | None = None,
) -> str:
    """Email every approved user the new alerts they have not had yet. Returns a one-line summary
    for the job log; never raises (email must not fail the daily job)."""
    if mailer is None and not configured():
        return "Email: not configured (GMAIL_USER / GMAIL_APP_PASSWORD unset)"
    try:
        bundle = bundle or strategy_service.build_bundle(DataStore(session))
        _, new = notify.new_alerts(session, bundle)
        session.commit()
        if not new:
            return "Email: nothing new"
        users = recipients(session)
        if not users:
            return f"Email: {len(new)} new, no recipients"

        sent_keys = {
            (r.user_id, r.target, r.date, r.kind)
            for r in session.scalars(
                select(SignalEmail).where(SignalEmail.date.in_({row.date for *_, row in new}))
            )
        }
        todo = {
            u.id: [x for x in new if (u.id, x[3].target, x[3].date, x[3].kind) not in sent_keys] for u in users
        }
        todo = {uid: items for uid, items in todo.items() if items}
        if not todo:
            return f"Email: {len(new)} new, all sent already"

        sent, failed = 0, 0
        now = now or datetime.now()
        by_id = {u.id: u for u in users}
        with (mailer or gmail)() as deliver:
            for uid, items in todo.items():
                subject, text, body_html = compose([(tid, a, day) for tid, a, day, _ in items])
                try:
                    deliver(by_id[uid].email, subject, text, body_html)
                except Exception:
                    failed += 1
                    log.exception("email to user=%s failed", uid)
                    continue
                for *_, row in items:
                    session.add(SignalEmail(target=row.target, date=row.date, kind=row.kind, user_id=uid, sent_at=now))
                session.commit()
                sent += 1
        return f"Email: sent to {sent} user(s)" + (f", {failed} failed" if failed else "")
    except Exception as e:
        session.rollback()
        log.exception("email alerts failed")
        return f"Email: failed ({e.__class__.__name__})"


def main() -> None:
    from market.db import SessionLocal, init_db

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print who would get which alerts; send nothing")
    ap.add_argument("--test", metavar="ADDRESS", help="send one test email to ADDRESS")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.test:
        if not configured():
            raise SystemExit("GMAIL_USER / GMAIL_APP_PASSWORD are not set (backend/.env)")
        with gmail() as deliver:
            deliver(args.test, "策略一：測試信", "✅ Email 通知設定成功。", "<p>✅ Email 通知設定成功。</p>")
        print("sent")
        return

    init_db()
    with SessionLocal() as session:
        bundle = strategy_service.build_bundle(DataStore(session))
        if args.dry_run:
            _, new = notify.new_alerts(session, bundle)
            users = recipients(session)
            print(f"{len(new)} new alert(s) → {len(users)} recipient(s): {', '.join(u.email for u in users) or '-'}")
            if new:
                print(compose([(tid, a, day) for tid, a, day, _ in new])[1])
            session.rollback()  # dry run: record nothing
            return
        print(send(session, bundle))


if __name__ == "__main__":
    main()
