"""
    The main entry point for the Discord bot and API.
    Its job is to stitch togeher both the `./bot` and `./api` together.
"""

# ------- general imports -------
import asyncio
import os
import logging
from pathlib import Path
from time import perf_counter
from core.config import get_config
from core.database import engine

# ------- discord related imports -------
from discord.ext import commands
from bot.logging_setup import configure_bot_logging
from bot import INTENTS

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
            pass
        else:
            displayed = repr(value)
        lines.append(f"  {name:<34} {displayed}")

    lines.append(
        f"  {'ALLOWED_ORIGINS_LIST':<34} "
        f"{settings.allowed_origins_list!r}"
    )
    return "\n".join(lines)

# ------- alogger setup ------- 
botLogger = configure_bot_logging()
apiLogger = configure_api_logging()

# intercept the sqlalchemy logger and force it to throw safe logs
logging.getLogger("sqlalchemy.engine").setLevel(
    logging.INFO if config.DEBUG else logging.WARNING
)

# ------- bot class ------- 
class MyBot(commands.Bot):
    def __init__(self):
        super().__init__(application_id=config.APP_ID, command_prefix="!", intents=INTENTS)

    async def setup_hook(self):
        await self.load_cogs_recursively()

    async def load_cogs_recursively(self, root="bot/cogs"):
        botLogger.info("--------------- Begin Loading Cogs Recursively ---------------")
        root = root.replace("\\", "/")  # normalize path

        for dirpath, _, filenames in os.walk(root):
            module_base = dirpath.replace("/", ".")

            for filename in filenames:
                if not filename.endswith(".py"):
                    continue

                # Reject files containing "_" at the begining
                if filename.startswith("_"):
                    continue

                module_name = filename[:-3]
                extension_path = f"{module_base}.{module_name}"

                try:
                    await self.load_extension(extension_path)
                    botLogger.info(f"loaded: {module_name} " + f"({extension_path})" if config.DEBUG == True else "")
                except (commands.ExtensionError, commands.ExtensionFailed, commands.ExtensionNotLoaded, commands.ExtensionNotFound, commands.ExtensionAlreadyLoaded) as e:
                    botLogger.exception(f"Exception triggered at: {extension_path}\n {e}")

        botLogger.info("-------------- Finished Loading Cogs Recursively --------------")

    async def on_ready(self):
        botLogger.info(f"logged in as {self.user}")

# ------- FastAPI ------- 
@asynccontextmanager
async def lifespan(app: FastAPI):
    # production safeguard check
    if config.ENVIRONMENT.lower() == "production":
        env_path = Path(".env").resolve()
        errors = []
        
        if config.DEBUG is True:
            errors.append("  DEBUG=true (DEBUG cannot be True in production)")
        if not config.API_ENABLED:
            errors.append("  API_ENABLED=false (API must be enabled in production)")
        if config.BOT_ENABLED:
            errors.append("  BOT_ENABLED=true (Bot must be disabled in production unless separately deployed)")
            
        if errors:
            apiLogger.error(
                f'\nFile "{env_path}" has invalid production configurations:\n' +
                "\n".join(errors)
            )
        os._exit(1)

    bot: MyBot | None = None
    bot_task: asyncio.Task[None] | None = None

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

    if config.BOT_ENABLED:
        apiLogger.info("Atempting to run the Discord bot; Check the discord bots log to confirm it is running.")
        bot = MyBot()
        bot_task = asyncio.create_task(
            bot.start(token=config.BOT_TOKEN), name="discord-bot"
        )

        def log_bot_failure(task: asyncio.Task[None]) -> None:
            if task.cancelled():
                return
            error = task.exception()
            if error is not None:
                botLogger.error(
                    "Discord bot stopped with an error",
                    exc_info=(type(error), error, error.__traceback__),
                )

        bot_task.add_done_callback(log_bot_failure)
            
    try:
        yield
    finally:
        try:
            if bot is not None and not bot.is_closed():
                await bot.close()
        finally:
            if bot_task is not None:
                if not bot_task.done():
                    bot_task.cancel()
                try:
                    await bot_task
                except asyncio.CancelledError:
                    pass
        apiLogger.info("FastAPI shutdown complete")

app: FastAPI | None = None
if config.API_ENABLED:
    app = FastAPI(
        title=config.APP_NAME,
        version=config.APP_VERSION,
        description=f"Backend API for {config.APP_NAME}",
        docs_url="/api/docs"                if config.DEBUG or config.ENVIRONMENT == "development" else None,
        redoc_url="/api/redocs"             if config.DEBUG or config.ENVIRONMENT == "development" else None,
        openapi_url="/api/openapi.json"     if config.DEBUG or config.ENVIRONMENT == "development" else None,
        lifespan=lifespan
    )

    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(accounts_router)
    app.include_router(crypto_router)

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

    @app.get("/api/health", tags=["Meta"])
    async def health_check():
        return {
            "status": "ok",
            "service": config.APP_NAME,
            "version": config.APP_VERSION,
            "environment": config.ENVIRONMENT,
            "bitcoin_network": config.BITCOIN_NETWORK,
            "bitcoin_broadcast_enabled": config.BITCOIN_BROADCAST_ENABLED,
            "bot_status": config.BOT_ENABLED,
        }

async def run_services() -> None:
    if config.API_ENABLED:
        if app is None:
            raise RuntimeError("API is enabled but the FastAPI application is missing")
        server = uvicorn.Server(uvicorn.Config(app, log_config=None))
        await server.serve()
        return

    if config.BOT_ENABLED:
        bot = MyBot()
        try:
            await bot.start(token=config.BOT_TOKEN)
        finally:
            if not bot.is_closed():
                await bot.close()
        return

    apiLogger.warning("Neither the Discord bot nor the API is enabled")


if __name__ == "__main__":
    asyncio.run(run_services())