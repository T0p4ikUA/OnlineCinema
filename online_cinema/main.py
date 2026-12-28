from typing import Any

from fastapi import Depends, FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse

from online_cinema.core.docs import AUTH_RESPONSES, DESCRIPTION, TAGS
from online_cinema.core.docs_auth import docs_user
from online_cinema.models import User
from online_cinema.routers import (
    accounts,
    admin,
    auth,
    cart,
    comments,
    favourites,
    health,
    movies,
    notifications,
    orders,
    payments,
    profile,
    reference,
    social,
)

app = FastAPI(
    title="Online Cinema API",
    version="1.0.0",
    description=DESCRIPTION,
    openapi_tags=TAGS,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/openapi.json", include_in_schema=False)
async def openapi_schema(_: User = Depends(docs_user)) -> dict[str, Any]:
    return app.openapi()


@app.get("/docs", include_in_schema=False)
async def swagger_ui(_: User = Depends(docs_user)) -> HTMLResponse:
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=f"{app.title} - Swagger UI",
        swagger_ui_parameters={"persistAuthorization": True},
    )


@app.get("/redoc", include_in_schema=False)
async def redoc_ui(_: User = Depends(docs_user)) -> HTMLResponse:
    return get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")


app.include_router(health.router)
app.include_router(accounts.router)
app.include_router(auth.router)
app.include_router(profile.router, responses=AUTH_RESPONSES)
app.include_router(admin.router, responses=AUTH_RESPONSES)
app.include_router(movies.router)
app.include_router(reference.genres_router)
app.include_router(reference.stars_router)
app.include_router(reference.directors_router)
app.include_router(reference.certifications_router)
app.include_router(social.router)
app.include_router(comments.router)
app.include_router(favourites.router, responses=AUTH_RESPONSES)
app.include_router(notifications.router, responses=AUTH_RESPONSES)
app.include_router(cart.router, responses=AUTH_RESPONSES)
app.include_router(cart.purchases_router, responses=AUTH_RESPONSES)
app.include_router(cart.admin_router, responses=AUTH_RESPONSES)
app.include_router(orders.router, responses=AUTH_RESPONSES)
app.include_router(orders.admin_router, responses=AUTH_RESPONSES)
app.include_router(payments.router)
app.include_router(payments.admin_router, responses=AUTH_RESPONSES)
