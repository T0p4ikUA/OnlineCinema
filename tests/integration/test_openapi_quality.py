from online_cinema.main import app


def test_every_endpoint_is_documented() -> None:
    schema = app.openapi()
    missing = [
        f"{method.upper()} {path}"
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        if not operation.get("description")
    ]
    assert missing == [], f"Add a docstring to: {missing}"
