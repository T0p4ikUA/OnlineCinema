# Online Cinema API

Backend for an online cinema: movie catalog, social features, shopping cart,
orders and Stripe payments. Built with FastAPI, PostgreSQL, Celery, Redis,
MinIO and Docker.

## Features

- **Accounts:** registration with email activation (24h token, resend), JWT
  access/refresh login and logout, password change and reset, password
  complexity validation, USER / MODERATOR / ADMIN roles, user profile with an
  avatar stored in MinIO.
- **Movies:** catalog with pagination, filters (year, IMDb rating, genre),
  sorting (price, year, popularity, rating, name), search by title,
  description, actor and director, genres with movie counts, moderator CRUD for
  movies, genres, actors, directors and certifications.
- **Social:** likes and dislikes, 1-10 ratings, comments with replies and
  comment likes, notifications about replies and likes, favorites with the same
  search, filters and sorting.
- **Cart and orders:** cart rules (no duplicates, no repeat purchases), order
  creation with validation, cancellation before payment, price revalidation
  before payment, moderator views with filters.
- **Payments:** Stripe Checkout, webhook-driven order status, email
  confirmation, refunds, payment history, moderator views with filters.
- **Background jobs:** Celery workers send emails; Celery Beat periodically
  removes expired activation, password reset and refresh tokens.
- **API documentation:** OpenAPI 3.1 (Swagger UI and ReDoc), visible only to
  authorized users.

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL 16, Redis,
Celery + Beat, MinIO (S3 compatible, `pgsty/silo` image), Stripe, Poetry,
Docker Compose, pytest, GitHub Actions.

## Quick start

```bash
cp .env.example .env        # on Windows: copy .env.example .env
docker compose up --build
```

Migrations are applied automatically when the `web` container starts, and the
`avatars` bucket is created by the `minio_setup` service.

| Service | URL |
|---|---|
| API documentation | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| Health check | http://localhost:8000/health |
| MailHog (all emails) | http://localhost:8025 |
| MinIO console | http://localhost:9001 |

Create the first administrator:

```bash
docker compose run --rm web python -m online_cinema.scripts.create_admin admin@example.com "Str0ng!Pass"
```

### Using the documentation

`/docs`, `/redoc` and `/openapi.json` are protected with HTTP Basic: sign in
with the email and password of any active account. In Swagger UI press
**Authorize** and paste the `access_token` from
`POST /api/v1/accounts/login` (without the `Bearer` prefix). Access tokens live
15 minutes; use `POST /api/v1/accounts/refresh` to get a new one.

## Configuration

All settings are environment variables, see `.env.example`.

| Variable | Purpose |
|---|---|
| `POSTGRES_*` | database connection (`POSTGRES_HOST=db` inside Docker) |
| `SECRET_KEY` | JWT signing key, use a long random string |
| `BASE_URL` | public API URL, used in email links and Stripe redirects |
| `MINIO_ENDPOINT` / `MINIO_PUBLIC_URL` | internal and browser-facing MinIO addresses |
| `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` / `MINIO_BUCKET` | MinIO credentials and bucket |
| `SMTP_HOST` / `SMTP_PORT` | mail server (MailHog in development) |
| `STRIPE_SECRET_KEY` / `STRIPE_WEBHOOK_SECRET` | Stripe keys |

Never commit `.env`.

## API overview

| Area | Main endpoints |
|---|---|
| Accounts | `POST /api/v1/accounts/register`, `GET .../activate`, `POST .../resend-activation` |
| Auth | `POST /api/v1/accounts/login`, `refresh`, `logout`, `change-password`, `forgot-password`, `reset-password` |
| Profile | `GET/PATCH /api/v1/profile`, `POST /api/v1/profile/avatar` |
| Catalog | `GET /api/v1/movies`, `GET /api/v1/movies/{id}`, `GET /api/v1/genres` |
| Moderation | `POST/PATCH/DELETE /api/v1/movies`, `/genres`, `/stars`, `/directors`, `/certifications` |
| Social | `PUT .../reaction`, `PUT .../rating`, `GET .../stats`, comments, `/api/v1/notifications`, `/api/v1/favorites` |
| Cart | `GET/DELETE /api/v1/cart`, `POST /api/v1/cart/items`, `GET /api/v1/purchases` |
| Orders | `POST/GET /api/v1/orders`, `POST .../cancel`, `POST .../pay`, `POST .../refund` |
| Payments | `GET /api/v1/payments`, `POST /api/v1/webhooks/stripe` |
| Admin | `/api/v1/admin/users`, `/admin/carts`, `/admin/orders`, `/admin/payments` |

The full list with schemas and examples is in the interactive documentation.

## Roles

| Role | Permissions |
|---|---|
| USER | browse, react, comment, favorites, cart, orders, payments |
| MODERATOR | everything above, manage the catalog, view carts, orders and payments |
| ADMIN | everything above, manage users and groups, activate accounts manually |

## Payments (local testing)

1. Put a Stripe **test** secret key into `.env` (`STRIPE_SECRET_KEY`).
2. Forward Stripe webhooks to your machine:
   ```bash
   docker run --rm -it stripe/stripe-cli listen --api-key <sk_test_key> --forward-to http://host.docker.internal:8000/api/v1/webhooks/stripe
   ```
3. Put the printed `whsec_...` value into `STRIPE_WEBHOOK_SECRET` and restart
   the API: `docker compose up -d --force-recreate web`.
4. Create an order, call `POST /api/v1/orders/{id}/pay` and open the returned
   `checkout_url`. Test card: `4242 4242 4242 4242` (any future date and CVC);
   a declined card: `4000 0000 0000 0002`.

## Tests

The suite has 152 tests: unit, integration and functional. Stripe and email
sending are mocked, so no external services or keys are needed.

```bash
docker compose up -d db redis
docker compose exec db createdb -U cinema cinema_test   # once
docker compose run --rm web pytest -q
docker compose run --rm web pytest -m unit              # or: integration, functional
docker compose run --rm web pytest --cov=online_cinema --cov-report=term-missing
```

## Code quality

`black`, `isort`, `flake8` and `mypy` (configured in `pyproject.toml`):

```bash
poetry run black . && poetry run isort . && poetry run flake8 online_cinema tests && poetry run mypy online_cinema
```

## CI/CD

GitHub Actions (`.github/workflows/ci.yml`) runs on every push and pull request:
formatting, import order, linting, type checks and tests against a PostgreSQL
service, with a coverage report.

Deployment: pushes to `main` that pass all checks can be deployed over SSH to an
Ubuntu server (AWS EC2 compatible) using `docker-compose.prod.yml`. The deploy
job is **disabled by default**. To enable it, set the repository variable
`DEPLOY_ENABLED=true` and the secrets `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`. The
server keeps its own `.env`; it is never overwritten by the pipeline.

## Project structure

```
online_cinema/
  core/       settings, security, dependencies, docs auth, Celery app
  db/         engine and session
  models/     SQLAlchemy models
  schemas/    Pydantic schemas
  routers/    API endpoints
  services/   business logic (catalog queries, storage, Stripe, fulfillment)
  tasks/      Celery tasks (emails, token cleanup)
  scripts/    management scripts (create_admin)
alembic/      database migrations
tests/        unit, integration, functional
```

## Database schemas

- [Accounts](https://dbdiagram.io/d/6b329f71ace9c339483ab1d2)
- [Movies](https://dbdiagram.io/d/6b32a165ace9c339483ac1ec)
- [Cart](https://dbdiagram.io/d/6b32a1ba6737974adbcf96d2)
- [Order_and_payments](https://dbdiagram.io/d/6b32a2056737974adbcf9945)
- [Social](https://dbdiagram.io/d/6b32a2596737974adbcf9bf3)
## Known limitations

- Access tokens are stateless: logout revokes the refresh token, while an issued
  access token stays valid until it expires (15 minutes).
- Notifications are stored in the database and are not sent by email.
- Region restrictions for movies are not modeled.
- Only full refunds are supported.
- MailHog is used as the mail catcher; real SMTP delivery would require extra
  configuration.