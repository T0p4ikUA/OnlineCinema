from fastapi import FastAPI

from online_cinema.routers import (
    accounts,
    admin,
    auth,
    health,
    movies,
    profile,
    reference,
)

app = FastAPI(title="Online Cinema API", version="0.1.0")
app.include_router(health.router)
app.include_router(accounts.router)
app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(admin.router)
app.include_router(movies.router)
app.include_router(reference.genres_router)
app.include_router(reference.stars_router)
app.include_router(reference.directors_router)
app.include_router(reference.certifications_router)
