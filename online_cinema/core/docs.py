from typing import Any

DESCRIPTION = """
Online cinema backend: catalog, social features, cart, orders and payments.

**Authentication.** Log in with `POST /api/v1/accounts/login`, then press
**Authorize** and paste the `access_token`. Access tokens live 15 minutes;
use `POST /api/v1/accounts/refresh` to get a new one.

**Roles.** USER, MODERATOR (manages the catalog, sees carts, orders and
payments) and ADMIN (also manages users).
"""

TAGS: list[dict[str, str]] = [
    {"name": "health", "description": "Service health check."},
    {"name": "accounts", "description": "Registration and account activation."},
    {"name": "auth", "description": "Login, tokens and password management."},
    {"name": "profile", "description": "User profile and avatar."},
    {"name": "admin", "description": "Moderator and admin tools."},
    {
        "name": "movies",
        "description": "Catalog with pagination, filters, sorting, search.",
    },
    {"name": "genres", "description": "Genres with movie counts."},
    {"name": "stars", "description": "Actors."},
    {"name": "directors", "description": "Directors."},
    {"name": "certifications", "description": "Age certifications."},
    {
        "name": "reactions and ratings",
        "description": "Likes, dislikes, 1-10 ratings, stats.",
    },
    {"name": "comments", "description": "Comments, replies and comment likes."},
    {"name": "notifications", "description": "Notifications about replies and likes."},
    {"name": "favorites", "description": "Favorite movies with catalog features."},
    {"name": "cart", "description": "Shopping cart."},
    {"name": "purchases", "description": "Purchased movies."},
    {"name": "orders", "description": "Orders created from the cart."},
    {"name": "payments", "description": "Stripe checkout, webhook, refunds, history."},
]

AUTH_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, invalid or expired access token"},
    403: {"description": "Not enough permissions"},
}
