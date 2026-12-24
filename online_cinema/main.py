from fastapi import FastAPI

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
    profile,
    reference,
    social,
    orders,
    payments,
)

app = FastAPI(title="Online Cinema API", version="0.1.0")

app.include_router(orders.router)
app.include_router(orders.admin_router)
app.include_router(payments.router)
app.include_router(payments.admin_router)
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
app.include_router(social.router)
app.include_router(comments.router)
app.include_router(favourites.router)
app.include_router(notifications.router)
app.include_router(cart.router)
app.include_router(cart.purchases_router)
app.include_router(cart.admin_router)
