"""US-33: SMTP email notifications for high-priority flags."""

from dataclasses import dataclass
from email.message import EmailMessage
from html import escape
import smtplib


@dataclass(frozen=True)
class SmtpConfig:
    host: str | None
    port: int
    from_email: str | None
    username: str | None = None
    password: str | None = None
    starttls: bool = True

    @property
    def configured(self) -> bool:
        return bool(
            self.host
            and self.from_email
            and (not self.username or self.password)
        )


def is_high_priority(severity) -> bool:
    """Only HIGH-priority flags should notify the whole workspace."""
    return getattr(severity, "value", severity) == "HIGH"


def review_link(base_url: str, workspace_id: str, flag_id: str) -> str:
    return (
        f"{base_url.rstrip('/')}/workspaces/{workspace_id}/review"
        f"?flag={flag_id}"
    )


def build_message(*, sender: str, workspace_name: str, summary: str, link: str) -> EmailMessage:
    safe_workspace = escape(workspace_name)
    safe_summary = escape(summary)
    safe_link = escape(link, quote=True)
    message = EmailMessage()
    message["From"] = sender
    message["Subject"] = f"High priority flag in {workspace_name}"
    message.set_content(
        f"A high-priority flag was raised in {workspace_name}.\n\n"
        f"{summary}\n\nReview it in Cortex: {link}"
    )
    message.add_alternative(
        "<!doctype html><html><body>"
        f"<h1>High-priority flag</h1><p>Flagged in <strong>{safe_workspace}</strong>.</p>"
        f"<p>{safe_summary}</p>"
        f"<p><a href=\"{safe_link}\">Review this flag in Cortex</a></p>"
        "</body></html>",
        subtype="html",
    )
    return message


def send_high_priority_email(
    config: SmtpConfig,
    recipients: list[str],
    *,
    workspace_name: str,
    summary: str,
    link: str,
) -> bool:
    """Send one BCC message; return False when SMTP is not configured/no one can receive it."""
    recipients = sorted({address.strip() for address in recipients if address.strip()})
    if not config.configured or not recipients:
        return False

    message = build_message(
        sender=config.from_email,
        workspace_name=workspace_name,
        summary=summary,
        link=link,
    )
    message["To"] = "undisclosed-recipients:;"
    with smtplib.SMTP(config.host, config.port, timeout=15) as client:
        client.ehlo()
        if config.starttls:
            client.starttls()
            client.ehlo()
        if config.username:
            client.login(config.username, config.password or "")
        client.send_message(message, to_addrs=recipients)
    return True
