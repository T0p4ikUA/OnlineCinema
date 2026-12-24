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


@celery_app.task(
    autoretry_for=(OSError, smtplib.SMTPException),
    retry_backoff=True,
    max_retries=3,
)
def send_password_reset_email(email: str, token: str) -> None:
    send_email(
        to=email,
        subject="Reset your password",
        body=(
            "We received a request to reset your password.\n\n"
            "Send this token to POST "
            f"{settings.BASE_URL}/api/v1/accounts/reset-password together "
            "with your new password:\n\n"
            f"{token}\n\n"
            f"The token is valid for {settings.PASSWORD_RESET_TOKEN_EXPIRE_HOURS} "
            "hour(s). If you did not request this, ignore this email."
        ),
    )


@celery_app.task(
    autoretry_for=(OSError, smtplib.SMTPException),
    retry_backoff=True,
    max_retries=3,
)
def send_payment_confirmation_email(email: str, order_id: int, total: str) -> None:
    send_email(
        to=email,
        subject=f"Payment confirmation for order #{order_id}",
        body=(
            "Thank you for your purchase!\n\n"
            f"Order #{order_id} has been paid, total: {total}.\n"
            "Your movies are now available in your purchases."
        ),
    )
