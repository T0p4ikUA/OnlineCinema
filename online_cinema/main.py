from fastapi import FastAPI

from online_cinema.routers import health, accounts

app = FastAPI(title="Online Cinema API", version="0.1.0")
app.include_router(health.router)
app.include_router(accounts.router)
