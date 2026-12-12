"""SMTP delivery and one-time email-link creation."""

import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from hashlib import sha256

from flask import current_app, url_for

from .db import get_db


def send_email(recipient, subject, body):
    if not current_app.config["SMTP_HOST"] or not current_app.config["SMTP_FROM"]:
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = current_app.config["SMTP_FROM"]
    message["To"] = recipient
    message.set_content(body)
    try:
        context = ssl.create_default_context()
        if current_app.config["SMTP_USE_SSL"]:
            client = smtplib.SMTP_SSL(
                current_app.config["SMTP_HOST"], current_app.config["SMTP_PORT"],
                context=context, timeout=15,
            )
        else:
            client = smtplib.SMTP(
                current_app.config["SMTP_HOST"], current_app.config["SMTP_PORT"], timeout=15
            )
            client.starttls(context=context)
        with client:
            if current_app.config["SMTP_USERNAME"]:
                client.login(
                    current_app.config["SMTP_USERNAME"],
                    current_app.config["SMTP_PASSWORD"] or "",
                )
            client.send_message(message)
        return True
    except (OSError, smtplib.SMTPException):
        return False


def create_email_link(user_id, recipient, purpose):
    console_enabled = current_app.config.get("MAGIC_LINK_CONSOLE", False)
    smtp_configured = bool(current_app.config["SMTP_HOST"] and current_app.config["SMTP_FROM"])
    if not smtp_configured and not console_enabled:
        return False
    token = secrets.token_urlsafe(32)
    token_hash = sha256(token.encode("utf-8")).hexdigest()
    expires_at = time.time() + 15 * 60
    database = get_db()
    database.execute(
        "DELETE FROM magic_link_tokens WHERE user_id = ? AND purpose = ?",
        (user_id, purpose),
    )
    database.execute(
        "INSERT INTO magic_link_tokens (token_hash, user_id, purpose, expires_at) "
        "VALUES (?, ?, ?, ?)",
        (token_hash, user_id, purpose, expires_at),
    )
    database.commit()
    relative_url = url_for("confirm_email_link", token=token)
    link = current_app.config["PUBLIC_BASE_URL"].rstrip("/") + relative_url
    if purpose == "login":
        subject = "Your sign-in link"
        instruction = "Use this one-time link to sign in. It expires in 15 minutes."
    else:
        subject = "Verify your email address"
        instruction = "Use this link to verify your email address. It expires in 15 minutes."
    sent = False
    if smtp_configured:
        sent = send_email(
            recipient,
            subject,
            f"{instruction}\n\n{link}\n\nIf you did not request this, you can ignore this email.",
        )
    if console_enabled:
        current_app.logger.warning(
            "LOCAL DEVELOPMENT ONLY: one-time %s link: %s", purpose, link
        )
    if not sent and not console_enabled:
        database.execute("DELETE FROM magic_link_tokens WHERE token_hash = ?", (token_hash,))
        database.commit()
        return False
    return "sent" if sent else "console"
