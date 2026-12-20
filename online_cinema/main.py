from fastapi import FastAPI

from online_cinema.routers import accounts, admin, auth, health, profile

app = FastAPI(title="Online Cinema API", version="0.1.0")
app.include_router(health.router)
app.include_router(accounts.router)
app.include_router(auth.router)
app.include_router(profile.router)
app.include_router(admin.router)
