import logging
import re
from email.message import EmailMessage
from urllib.parse import unquote, urlsplit

import aiosmtplib

from erivo.core.settings import Settings

logger = logging.getLogger(__name__)


async def send_link(settings: Settings, email: str, subject: str, link: str, validity: str) -> None:
    if not settings.EMAIL_URL or not re.fullmatch(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+", email):
        return
    try:
        smtp = urlsplit(settings.EMAIL_URL)
        host = urlsplit(settings.PUBLIC_URL).hostname
        sender = unquote(smtp.username or "")
        message = EmailMessage()
        message["From"] = sender if "@" in sender else f"erivo@{host}"
        message["To"] = email
        message["Subject"] = subject
        message.set_content(
            f"{subject}\n\n{settings.PUBLIC_URL.rstrip('/')}/{link}\n\n"
            f"This link expires in {validity}. Ignore this email if you did not expect it."
        )
        await aiosmtplib.send(
            message,
            hostname=smtp.hostname,
            port=smtp.port or (465 if smtp.scheme == "smtps" else 587),
            username=sender or None,
            password=unquote(smtp.password) if smtp.password else None,
            use_tls=smtp.scheme == "smtps",
            timeout=15,
        )
    except Exception as error:
        logger.error("Account email delivery failed (%s)", type(error).__name__)
