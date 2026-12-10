from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.notifications.contradictions import (
    SmtpConfig,
    build_message,
    is_high_priority,
    review_link,
    send_high_priority_email,
)
from app.pruning.detect import FlagRule, Severity
from app.services.flag_notifications import notify_high_flags


@pytest.mark.parametrize(
    ("rule", "severity", "expected"),
    [
        ("CONTRADICTED", "HIGH", True),
        ("CONTRADICTED", "MEDIUM", False),
        ("CONTRADICTED", "LOW", False),
        ("STALE", "HIGH", True),
    ],
)
def test_only_high_priority_flags_are_notification_candidates(rule, severity, expected):
    assert is_high_priority(severity) is expected


def test_review_link_points_to_the_specific_queue_finding():
    assert review_link("https://cortex.example/", "workspace", "flag") == (
        "https://cortex.example/workspaces/workspace/review?flag=flag"
    )


def test_html_email_escapes_workspace_and_finding_text():
    message = build_message(
        sender="alerts@example.test",
        workspace_name="R&D <core>",
        summary="A < B & C",
        link="https://cortex.example/review?flag=abc",
    )

    html = message.get_body("html").get_content()
    assert "R&amp;D &lt;core&gt;" in html
    assert "A &lt; B &amp; C" in html
    assert 'href="https://cortex.example/review?flag=abc"' in html


def test_smtp_sends_a_bcc_message_to_all_unique_recipients():
    config = SmtpConfig(
        host="smtp.example.test",
        port=587,
        from_email="alerts@example.test",
        username="mailer",
        password="secret",
    )
    with patch("app.notifications.contradictions.smtplib.SMTP") as smtp_factory:
        client = smtp_factory.return_value.__enter__.return_value
        sent = send_high_priority_email(
            config,
            ["member@example.test", "member@example.test", "other@example.test"],
            workspace_name="Core",
            summary="Two decisions conflict.",
            link="https://cortex.example/workspaces/core/review?flag=123",
        )

    assert sent is True
    smtp_factory.assert_called_once_with("smtp.example.test", 587, timeout=15)
    client.starttls.assert_called_once()
    client.login.assert_called_once_with("mailer", "secret")
    message = client.send_message.call_args.args[0]
    recipients = client.send_message.call_args.kwargs["to_addrs"]
    assert message["To"] == "undisclosed-recipients:;"
    assert set(recipients) == {"member@example.test", "other@example.test"}
    assert message.get_body("html") is not None


def test_smtp_delivery_is_skipped_when_not_configured():
    config = SmtpConfig(host=None, port=587, from_email=None)
    with patch("app.notifications.contradictions.smtplib.SMTP") as smtp_factory:
        assert send_high_priority_email(
            config,
            ["member@example.test"],
            workspace_name="Core",
            summary="Two decisions conflict.",
            link="https://cortex.example/review",
        ) is False
    smtp_factory.assert_not_called()


def test_authenticated_smtp_is_disabled_until_a_password_is_set():
    config = SmtpConfig(
        host="smtp.gmail.com",
        port=587,
        from_email="alerts@example.test",
        username="mailer@example.test",
    )

    assert config.configured is False


def test_dispatch_selects_only_unreviewed_high_priority_flags(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from_email", "alerts@example.test")
    monkeypatch.setattr(settings, "smtp_username", None)
    insert_statement = MagicMock()
    insert_statement.values.return_value.on_conflict_do_nothing.return_value = object()
    workspace_id = "3b07b40d-c3bd-40fc-8cb2-6a5a57fe223f"
    session = SimpleNamespace(
        get=lambda *_args: SimpleNamespace(name="Core"),
        scalars=lambda *_args: SimpleNamespace(all=lambda: ["member@example.test"]),
        execute=lambda *_args: SimpleNamespace(rowcount=1),
        commit=lambda: None,
    )
    make_flag = lambda severity, rule, flag_id: SimpleNamespace(
        id=flag_id,
        fingerprint=f"fingerprint-{severity}",
        summary="A high-priority issue needs review.",
        rule=rule,
        severity=severity,
    )
    entries = [
        SimpleNamespace(
            flag=make_flag(Severity.HIGH, FlagRule.CONTRADICTED, "0123456789abcdef"),
            review=None,
        ),
        SimpleNamespace(
            flag=make_flag(Severity.MEDIUM, FlagRule.STALE, "aaaaaaaaaaaaaaaa"),
            review=None,
        ),
        SimpleNamespace(
            flag=make_flag(Severity.HIGH, FlagRule.THIN, "fedcba9876543210"),
            review=None,
        ),
        SimpleNamespace(
            flag=make_flag(Severity.HIGH, FlagRule.CONTRADICTED, "bbbbbbbbbbbbbbbb"),
            review=object(),
        ),
    ]

    with (
        patch("app.services.flag_notifications.insert", return_value=insert_statement),
        patch("app.services.flag_notifications.send_high_priority_email") as send,
    ):
        notify_high_flags(session, workspace_id, entries)

    assert send.call_count == 2
    assert all(call.args[1] == ["member@example.test"] for call in send.call_args_list)
    assert {call.kwargs["link"].rsplit("=", 1)[-1] for call in send.call_args_list} == {
        "0123456789abcdef",
        "fedcba9876543210",
    }


def test_dispatch_skips_a_fingerprint_already_sent(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from_email", "alerts@example.test")
    session = SimpleNamespace(
        get=lambda *_args: SimpleNamespace(name="Core"),
        scalars=lambda *_args: SimpleNamespace(all=lambda: ["member@example.test"]),
        execute=lambda *_args: SimpleNamespace(rowcount=0),
        commit=lambda: None,
    )
    flag = SimpleNamespace(
        id="0123456789abcdef",
        fingerprint="same-content",
        summary="Decision A conflicts with decision B.",
        rule=FlagRule.CONTRADICTED,
        severity=Severity.HIGH,
    )
    entry = SimpleNamespace(flag=flag, review=None)

    with patch("app.services.flag_notifications.send_high_priority_email") as send:
        notify_high_flags(
            session, "3b07b40d-c3bd-40fc-8cb2-6a5a57fe223f", [entry]
        )

    send.assert_not_called()
