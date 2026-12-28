from datetime import timedelta

import pytest

from online_cinema.core import security
from online_cinema.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    validate_password_strength,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("Str0ng!Pass")
    assert hashed != "Str0ng!Pass"
    assert verify_password("Str0ng!Pass", hashed)
    assert not verify_password("Wrong!Pass1", hashed)


def test_verify_password_handles_too_long_input() -> None:
    hashed = hash_password("Str0ng!Pass")
    assert verify_password("A1!" + "a" * 100, hashed) is False


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("Sh0rt!", "at least 8"),
        ("A1!" + "a" * 100, "at most 72"),
        ("alllower1!", "uppercase"),
        ("ALLUPPER1!", "lowercase"),
        ("NoDigits!!", "digit"),
        ("NoSpecial12", "special"),
    ],
)
def test_password_strength_rejects(password: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_password_strength(password)


@pytest.mark.parametrize("password", ["Str0ng!Pass", "Java2026__"])
def test_password_strength_accepts(password: str) -> None:
    assert validate_password_strength(password) == password


def test_access_token_roundtrip() -> None:
    assert decode_token(create_access_token(42), "access") == 42


def test_token_type_is_checked() -> None:
    refresh, _ = create_refresh_token(1)
    with pytest.raises(ValueError):
        decode_token(refresh, "access")


def test_expired_token_is_rejected() -> None:
    token, _ = security._encode(1, "access", timedelta(seconds=-5))
    with pytest.raises(ValueError):
        decode_token(token, "access")


def test_tampered_token_is_rejected() -> None:
    with pytest.raises(ValueError):
        decode_token(create_access_token(1) + "tampered", "access")


def test_refresh_tokens_are_unique() -> None:
    first, _ = create_refresh_token(1)
    second, _ = create_refresh_token(1)
    assert first != second
