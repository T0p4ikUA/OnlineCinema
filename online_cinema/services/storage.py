import uuid
from typing import Any

import boto3
from botocore.client import Config

from online_cinema.core.config import settings


def _client(endpoint: str) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=settings.MINIO_ROOT_USER,
        aws_secret_access_key=settings.MINIO_ROOT_PASSWORD,
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def upload_avatar(user_id: int, content: bytes, content_type: str, ext: str) -> str:
    client = _client(settings.MINIO_ENDPOINT)
    key = f"{user_id}/{uuid.uuid4().hex}.{ext}"
    client.put_object(
        Bucket=settings.MINIO_BUCKET,
        Key=key,
        Body=content,
        ContentType=content_type,
    )
    return key


def delete_avatar(key: str) -> None:
    _client(settings.MINIO_ENDPOINT).delete_object(
        Bucket=settings.MINIO_BUCKET, Key=key
    )


def avatar_url(key: str) -> str:
    return str(
        _client(settings.MINIO_PUBLIC_URL).generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.MINIO_BUCKET, "Key": key},
            ExpiresIn=3600,
        )
    )
