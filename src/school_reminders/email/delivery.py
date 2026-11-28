"""Send plain-text digests using authenticated SMTP over TLS."""

import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage

from school_reminders.local_config import read_local_env


class DeliveryConfigurationError(ValueError):
    """An invalid delivery setting, reported without its value."""


class DeliveryError(ValueError):
    """An SMTP failure with a diagnostic suitable for logs."""

    diagnostic = "SMTP delivery failed. Check SMTP_HOST and SMTP_PORT, then check your inbox before retrying."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(self.diagnostic if message is None else message)


class DeliveryAuthenticationError(DeliveryError):
    """The SMTP server rejected the configured login."""

    diagnostic = "SMTP authentication failed. Check EMAIL_FROM and SMTP_PASSWORD."


def _read_settings() -> dict[str, str | None]:
    return {**read_local_env(), **os.environ}


@dataclass(frozen=True)
class EmailDelivery:
    sender: str
    password: str = field(repr=False)
    recipient: str
    host: str
    port: int

    @classmethod
    def configured(cls) -> "EmailDelivery | None":
        """Load opt-in delivery settings, preferring environment variables."""
        settings = _read_settings()
        enabled = (settings.get("EMAIL_ENABLED") or "false").strip().lower()
        if enabled == "false":
            return None
        if enabled != "true":
            raise DeliveryConfigurationError("EMAIL_ENABLED must be true or false.")
        return cls._from_settings(settings)

    @classmethod
    def required(cls) -> "EmailDelivery":
        """Load mandatory SMTP settings for a job that always sends a digest."""
        return cls._from_settings(_read_settings())

    @classmethod
    def _from_settings(cls, settings: dict[str, str | None]) -> "EmailDelivery":
        sender = (settings.get("EMAIL_FROM") or "").strip()
        recipient = (settings.get("EMAIL_TO") or "").strip()
        for name, value in (("EMAIL_FROM", sender), ("EMAIL_TO", recipient)):
            if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", value):
                raise DeliveryConfigurationError(f"Set {name} to a single email address.")
        password = settings.get("SMTP_PASSWORD")
        if not password:
            raise DeliveryConfigurationError("Set SMTP_PASSWORD for email delivery.")
        host = (settings.get("SMTP_HOST") or "smtp.gmail.com").strip()
        try:
            port = int(settings.get("SMTP_PORT") or "465")
        except ValueError as error:
            raise DeliveryConfigurationError("SMTP_PORT must be an integer between 1 and 65535.") from error
        if not 1 <= port <= 65535:
            raise DeliveryConfigurationError("SMTP_PORT must be between 1 and 65535.")
        return cls(sender, password, recipient, host, port)

    def send(self, lines: list[str], *, subject: str = "School reminders — scan summary") -> None:
        """Submit one digest. Avoid automatic retries after an ambiguous response."""
        digest = EmailMessage()
        digest["From"] = self.sender
        digest["To"] = self.recipient
        digest["Subject"] = subject
        digest.set_content("\n".join(lines))
        try:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=30,
                                  context=ssl.create_default_context()) as smtp:
                smtp.login(self.sender, self.password)
                smtp.send_message(digest)
        except smtplib.SMTPAuthenticationError as error:
            raise DeliveryAuthenticationError() from error
        except OSError as error:
            raise DeliveryError() from error
