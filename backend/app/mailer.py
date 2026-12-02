"""Outgoing email over plain SMTP, so any provider's free tier works (Brevo, Gmail with an app
password, a self-hosted relay). Off when SMTP_HOST is unset: nothing is sent and the caller is
told so, which the API turns into "copy this link yourself" instead of pretending it emailed.

Messages carry one-time links, so a message is never logged with its body outside DEV_MODE."""

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.config import settings

log = logging.getLogger(__name__)


def enabled() -> bool:
    return bool(settings.smtp_host)


def _deliver(message: EmailMessage) -> None:
    host, port = settings.smtp_host or "", settings.smtp_port
    tls = ssl.create_default_context()
    # 465 is TLS from the first byte; anything else (587, 25) upgrades with STARTTLS.
    smtp = (
        smtplib.SMTP_SSL(host, port, timeout=10, context=tls)
        if port == 465
        else smtplib.SMTP(host, port, timeout=10)
    )
    with smtp:
        if port != 465:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=tls)
            elif host not in ("localhost", "127.0.0.1", "::1"):
                # Messages hold one-time links: never send them in the clear across a network.
                raise smtplib.SMTPException("SMTP server offers no TLS; not sending")
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password or "")
        smtp.send_message(message)


async def send(to: str, subject: str, body: str) -> bool:
    """True if the server accepted the message. False if email is off or delivery failed;
    callers fall back to showing the link, so a mail outage never blocks a reset or invite."""
    if not enabled():
        if settings.dev_mode:
            log.info("email off; would send to %s: %s\n%s", to, subject, body)
        else:
            log.info("email off; not sent: %s", subject)
        return False
    message = EmailMessage()
    message["From"] = settings.smtp_from or settings.smtp_user or ""
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        await asyncio.to_thread(_deliver, message)
    except (OSError, smtplib.SMTPException):
        log.warning("email not sent: %s", subject, exc_info=True)
        return False
    return True
