import pytest

from online_cinema.services import email as email_service
from online_cinema.tasks import email as email_tasks


class FakeSMTP:
    sent: list[object] = []

    def __init__(self, host: str, port: int, timeout: int | None = None) -> None:
        pass

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def send_message(self, message: object) -> None:
        FakeSMTP.sent.append(message)


def test_send_email_uses_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.sent = []
    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)
    email_service.send_email("to@example.com", "Subject", "Body")
    message = FakeSMTP.sent[0]
    assert message["To"] == "to@example.com"  # type: ignore[index]
    assert message["Subject"] == "Subject"  # type: ignore[index]


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        email_tasks,
        "send_email",
        lambda to, subject, body: sent.append((to, subject, body)),
    )
    return sent


def test_activation_email_contains_link(outbox: list[tuple[str, str, str]]) -> None:
    email_tasks.send_activation_email.run("a@example.com", "tok123")
    assert "activate?token=tok123" in outbox[0][2]


def test_reset_email_contains_token(outbox: list[tuple[str, str, str]]) -> None:
    email_tasks.send_password_reset_email.run("a@example.com", "reset-tok")
    assert "reset-tok" in outbox[0][2]


def test_payment_email_contains_order(outbox: list[tuple[str, str, str]]) -> None:
    email_tasks.send_payment_confirmation_email.run("a@example.com", 7, "15.50")
    assert "#7" in outbox[0][1]
    assert "15.50" in outbox[0][2]
