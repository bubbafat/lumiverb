"""The email Lumiverb sends: a password reset's link (SMTP_* in the env file)."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.mime.text import MIMEText

from src.server.config import get_settings

logger = logging.getLogger(__name__)


def send(to: str, subject: str, text: str) -> None:
    """Sent after its request was answered, so what goes wrong is told to the log alone.

    The mail server's certificate and name are checked first (Python checks neither without a context): the
    password, and the link in the text, go to that server and nobody else. One that stops answering is given up on.
    """
    settings = get_settings()
    msg = MIMEText(text)
    msg["Subject"], msg["From"], msg["To"] = subject, settings.smtp_from, to
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_sec or None) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except OSError as exc:  # as are smtplib's own errors, a certificate that won't do, and no answer in time
        logger.error("An email couldn't be sent through %s:%s: %s: %s", settings.smtp_host, settings.smtp_port,
                     type(exc).__name__, exc)
