import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger("cloudguard.email")

# Captured messages in test mode so tests can read links without real SMTP.
OUTBOX: list[EmailMessage] = []


def email_configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host) or s.env == "test"


def send(to: str, subject: str, body: str) -> bool:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if s.env == "test":
        OUTBOX.append(msg)
        return True
    if not s.smtp_host:
        log.info("email not sent: SMTP not configured", extra={"subject": subject})
        return False
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return True
    except Exception as exc:  # never leak SMTP credentials into logs
        log.warning("email send failed", extra={"error": type(exc).__name__})
        return False
