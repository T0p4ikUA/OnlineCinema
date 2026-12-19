import smtplib

from online_cinema.core.celery_app import celery_app
from online_cinema.core.config import settings
from online_cinema.services.email import send_email


@celery_app.task(
    autoretry_for=(OSError, smtplib.SMTPException),
    retry_backoff=True,
    max_retries=3,
)
def send_activation_email(email: str, token: str) -> None:
    link = f"{settings.BASE_URL}/api/v1/accounts/activate?token={token}"
    send_email(
        to=email,
        subject="Activate your account",
        body=(
            "Welcome to Online Cinema!\n\n"
            f"Activate your account: {link}\n\n"
            f"The link is valid for {settings.ACTIVATION_TOKEN_EXPIRE_HOURS} hours."
        ),
    )
