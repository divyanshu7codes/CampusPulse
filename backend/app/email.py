"""Email delivery behind one small interface.

Backends (chosen by EMAIL_BACKEND):
- memory:  keeps messages in MEMORY_OUTBOX (tests only).
- console: writes the message to stdout (local development only; the message,
           including any link, is visible to whoever can read the process output).
- smtp:    sends with the standard library's smtplib (no third-party package), verifying
           the server's TLS certificate and hostname for starttls and ssl.

Callers use EmailService and never talk to SMTP directly. Nothing here logs message
bodies, links or credentials.
"""
import smtplib
import ssl
import sys
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from email.utils import parseaddr
from typing import Protocol

from app.config import settings


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str


class EmailBackend(Protocol):
    name: str

    def send(self, message: OutgoingEmail) -> None: ...


MEMORY_OUTBOX: list[OutgoingEmail] = []


class MemoryBackend:
    name = "memory"

    def send(self, message: OutgoingEmail) -> None:
        MEMORY_OUTBOX.append(message)


class ConsoleBackend:
    name = "console"

    def __init__(self, stream=None):
        self.stream = stream

    def send(self, message: OutgoingEmail) -> None:
        stream = self.stream or sys.stdout
        stream.write("\n===== DEVELOPMENT EMAIL (console backend, not delivered) =====\n"
                     f"To: {message.to}\nSubject: {message.subject}\n\n{message.text}\n"
                     "===== END DEVELOPMENT EMAIL =====\n")
        stream.flush()


class SmtpBackend:
    name = "smtp"

    def __init__(self, *, host: str, port: int, username: str, password: str, security: str, sender: str, timeout: float):
        if not host:
            raise ValueError("SMTP_HOST is required when EMAIL_BACKEND=smtp")
        if not parseaddr(sender)[1]:
            raise ValueError("EMAIL_FROM must contain an email address")
        if security not in ("starttls", "ssl", "none"):
            raise ValueError("SMTP_SECURITY must be starttls, ssl or none")
        self.host, self.port, self.username, self._password = host, port, username, password
        self.security, self.sender, self.timeout = security, sender, timeout

    def __repr__(self) -> str:  # never show the password in logs or debuggers
        return f"SmtpBackend(host={self.host!r}, port={self.port}, security={self.security!r})"

    def send(self, message: OutgoingEmail) -> None:
        mime = MimeMessage()
        mime["From"], mime["To"], mime["Subject"] = self.sender, message.to, message.subject
        mime.set_content(message.text)
        # Verify the server's certificate and hostname. Without an explicit context smtplib
        # encrypts but accepts any certificate, so the login could be sent to an impostor.
        context = ssl.create_default_context()
        if self.security == "ssl":
            connection = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context)
        else:
            connection = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        with connection as server:
            if self.security == "starttls":
                server.starttls(context=context)
            if self.username:
                server.login(self.username, self._password)
            server.send_message(mime)


def build_backend() -> EmailBackend:
    if settings.email_backend == "memory":
        return MemoryBackend()
    if settings.email_backend == "smtp":
        return SmtpBackend(host=settings.smtp_host, port=settings.smtp_port, username=settings.smtp_username,
                           password=settings.smtp_password, security=settings.smtp_security,
                           sender=settings.email_from, timeout=settings.smtp_timeout_seconds)
    return ConsoleBackend()


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}•••@{domain}" if domain else "•••"


class EmailService:
    def __init__(self, backend: EmailBackend | None = None):
        self.backend = backend or build_backend()

    def send_verification_email(self, *, to: str, college_name: str, link: str, expires_hours: int) -> None:
        text = (
            "CampusPulse — confirm your college email\n\n"
            f"Confirm {mask_email(to)} for your CampusPulse account at {college_name}.\n\n"
            f"Open this link and choose “Verify my email”:\n{link}\n\n"
            f"The link expires in {expires_hours} hours and works once.\n\n"
            "If you did not create this account, ignore this email.\n"
        )
        self.backend.send(OutgoingEmail(to=to, subject="Confirm your college email for CampusPulse", text=text))


def get_email_service() -> EmailService:
    return EmailService()
