from celery import Celery
from celery.schedules import crontab

from online_cinema.core.config import settings

celery_app = Celery(
    "cinema",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["online_cinema.tasks.email", "online_cinema.tasks.cleanup"],
)

celery_app.conf.update(
    timezone="UTC",
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "delete-expired-activation-tokens": {
            "task": "online_cinema.tasks.cleanup.delete_expired_activation_tokens",
            "schedule": crontab(minute="*/30"),
        },
    },
)
