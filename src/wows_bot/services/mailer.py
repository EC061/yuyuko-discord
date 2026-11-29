"""Async SMTP email delivery for account verification and password reset."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from email.message import EmailMessage
from urllib.parse import quote

import aiosmtplib
from loguru import logger

from wows_bot.config import Settings

SendHook = Callable[[str, str, str], Awaitable[None]]


class MailerService:
    """Sends verification & password reset emails via SMTP (or custom hook in tests)."""

    def __init__(self, settings: Settings, *, send_hook: SendHook | None = None) -> None:
        self.settings = settings
        self._send_hook = send_hook

    @property
    def is_enabled(self) -> bool:
        return self._send_hook is not None or self.settings.smtp_configured

    async def send_email(self, to_email: str, subject: str, body_text: str) -> bool:
        if self._send_hook is not None:
            await self._send_hook(to_email, subject, body_text)
            return True
        if not self.settings.smtp_configured:
            logger.warning("SMTP is not configured; skipped sending '{}' email", subject)
            return False

        try:
            msg = EmailMessage()
            msg["From"] = self.settings.smtp_from
            msg["To"] = to_email
            msg["Subject"] = subject
            msg.set_content(body_text)

            await aiosmtplib.send(
                msg,
                hostname=self.settings.smtp_host,
                port=self.settings.smtp_port,
                username=self.settings.smtp_user or None,
                password=self.settings.smtp_password or None,
                use_tls=self.settings.smtp_use_tls,
                start_tls=self.settings.smtp_starttls and not self.settings.smtp_use_tls,
                timeout=15.0,
            )
            return True
        except Exception as exc:
            # Never log SMTP credentials
            logger.error("SMTP delivery failed ({}): {}", type(exc).__name__, subject)
            return False

    async def send_verification_email(self, to_email: str, token: str) -> bool:
        base = self.settings.api_public_url.rstrip("/")
        link = f"{base}/api/v1/auth/verify-email?token={quote(token, safe='')}"
        body = (
            "水表警察 / WoWS Stats Police\n\n"
            "Please verify your email address by clicking the link below or pasting the token in the desktop client:\n\n"
            f"Verification Link: {link}\n"
            f"Verification Token: {token}\n\n"
            "This link expires in 30 minutes. If you did not create this account, ignore this email."
        )
        return await self.send_email(to_email, "Verify your WoWS Stats Police email", body)

    async def send_password_reset_email(self, to_email: str, token: str) -> bool:
        body = (
            "水表警察 / WoWS Stats Police\n\n"
            "A password reset was requested for your account. Paste the token below into the desktop client to set a new password:\n\n"
            f"Password Reset Token: {token}\n\n"
            "This token expires in 30 minutes and can only be used once. "
            "If you did not request a password reset, you can safely ignore this email."
        )
        return await self.send_email(to_email, "Reset your WoWS Stats Police password", body)
