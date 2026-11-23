"""
    The main entry point for the Discord bot and API.
    Its job is to stitch togeher both the `./bot` and `./api` together.
    note that the bot 
"""

# ------- general imports -------
import asyncio
import os
import logging
from pathlib import Path
from time import perf_counter
from core.config import get_config
from core.database import engine

# ------- fastapi related -------
from contextlib import asynccontextmanager
from api.logging_setup import configure_api_logging
from api.router.accounts import router as accounts_router
from api.router.auth import router as auth_router
from api.router.crypto import router as crypto_router
from api.router.users import router as users_router
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from sqlalchemy import text

from starlette.exceptions import HTTPException as StarletteHTTPException
import uvicorn
from urllib.parse import urlsplit

# ------- setups ------- 
config = get_config()


def _redact_database_url(database_url: str) -> str:
    """Hide database credentials while preserving the address and database name."""
    parsed = urlsplit(database_url)
    if not parsed.hostname:
        return "<redacted>"

    username = parsed.username
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parsed.port:
        host = f"{host}:{parsed.port}"
    if username:
        host = f"{username}:<redacted>@{host}"
    return f"{parsed.scheme}://{host}{parsed.path}"


def _format_config_for_logging(settings) -> str:
    """Format every setting for development startup logs with credentials redacted."""
    secret_fields = {
        "BOT_TOKEN",
        "SECRET_KEY",
        "BITCOIN_RPC_USER",
        "BITCOIN_RPC_PASSWORD",
    }
    lines = ["Configuration:"]
    for name, value in settings.model_dump().items():
        if name == "DATABASE_URL":
            displayed = _redact_database_url(str(value))
        elif name in secret_fields:
            secret = str(value)
            displayed = "<unset>" if not secret else "<set; redacted>"
        elif name == "ALLOWED_ORIGINS":
            displayed = repr(value)
        else:
            displayed = repr(value)
        lines.append(f"  {name:<34} {displayed}")

    return "\n".join(lines)

# ------- logger setup -------
apiLogger = configure_api_logging()

# intercept the sqlalchemy logger and force it to throw safe logs
logging.getLogger("sqlalchemy.engine").setLevel(
    logging.INFO if config.DEBUG else logging.WARNING
)

# ------- FastAPI ------- 
@asynccontextmanager
async def lifespan(app: FastAPI):
    # production safeguard check
    if config.ENVIRONMENT.lower() == "production":
        env_path = Path(".env").resolve()
        errors = []
        
        if config.DEBUG is True:
            errors.append("  - DEBUG=true (DEBUG cannot be True in production)")

        if config.SECRET_KEY == "insecure-dev-secret-change-me":
            errors.append("  - SECRET_KEY is set to the default development value")

        if len(config.SECRET_KEY) < 32:
            errors.append("  - SECRET_KEY must be at least 32 characters long in production")

        if "localhost" in config.DATABASE_URL or "127.0.0.1" in config.DATABASE_URL:
            errors.append("  - DATABASE_URL must not point to localhost/127.0.0.1 in production")

        if "*" in config.ALLOWED_ORIGINS:
            errors.append("  - ALLOWED_ORIGINS must not use a wildcard ('*') in production")

        if errors:
            apiLogger.error(
                f'\nFile "{env_path}" has invalid production configurations:\n' +
                "\n".join(errors)
            )
            os._exit(1)
            

    apiLogger.info("Begining FastAPI")

    if config.DEBUG:
        # listing routes
        route_lines = []
        for route in app.routes:
            get_included_routes = getattr(route, "effective_route_contexts", None)
            routes = get_included_routes() if callable(get_included_routes) else [route]
            for included_route in routes:
                methods = (
                    ", ".join(
                        sorted(getattr(included_route, "methods", None) or [])
                    )
                    or "N/A"
                )
                path = (
                    getattr(included_route, "path_format", None)
                    or getattr(included_route, "path", None)
                    or "N/A"
                )
                route_lines.append(f"  {methods:<10} {path}")
        apiLogger.debug("Registered routes:\n%s", "\n".join(route_lines))

        # get config info
        if config.ENVIRONMENT == "development":
            apiLogger.debug(_format_config_for_logging(config))
        else:
            apiLogger.info("Enviroment is detected as production and so configuration is hidden")


    apiLogger.info("Database Active")
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as e:
        apiLogger.error(
            "Database startup connection check failed: %s",
            type(e).__name__,
        )

    try:
        yield
    finally:
        apiLogger.info("FastAPI shutdown complete")


app = FastAPI(
    title=config.APP_NAME,
    version=config.APP_VERSION,
    description=f"Backend API for {config.APP_NAME}",
    docs_url="/api/docs"                if config.DEBUG or config.ENVIRONMENT == "development" else None,
    redoc_url="/api/redocs"             if config.DEBUG or config.ENVIRONMENT == "development" else None,
    openapi_url="/api/openapi.json"     if config.DEBUG or config.ENVIRONMENT == "development" else None,
    lifespan=lifespan
)

# Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if not config.DEBUG:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = (perf_counter() - start_time) * 1000
        apiLogger.error(
            "%s %s failed after %.2f ms",
            request.method,
            request.url.path,
            duration_ms,
        )
        raise

    duration_ms = (perf_counter() - start_time) * 1000
    if response.status_code >= 500:
        level = logging.ERROR
    elif response.status_code >= 400:
        level = logging.WARNING
    else:
        level = logging.INFO
    apiLogger.log(
        level,
        "%s %s -> %d (%.2f ms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response

# Exception Handlers
@app.exception_handler(StarletteHTTPException)
async def handle_http_exception(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    if exc.status_code >= 500:
        apiLogger.error(
            "HTTP %d while handling %s %s",
            exc.status_code,
            request.method,
            request.url.path,
        )

    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_exception(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    apiLogger.debug(
        "Request validation failed for %s %s",
        request.method,
        request.url.path,
    )
    errors = [
        {
            "loc": [str(x) for x in error["loc"]],
            "msg": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})
@app.exception_handler(Exception)

async def handle_unexpected_exception(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    apiLogger.exception(
        "Unhandled %s while handling %s %s",
        type(exc).__name__,
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )

# routes
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(accounts_router)
app.include_router(crypto_router)

@app.get("/api/health", tags=["Meta"])
async def health_check():
    return {
        "status": "ok",
        "service": config.APP_NAME,
        "version": config.APP_VERSION,
        "environment": config.ENVIRONMENT,
        "bitcoin_network": config.BITCOIN_NETWORK,
        "bitcoin_broadcast_enabled": config.BITCOIN_BROADCAST_ENABLED,
    }