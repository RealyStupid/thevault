from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

import os
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from config.config_logger import configure_config_logging

config_logger = configure_config_logging()

class Configs(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database
    DATABASE_URL: str = "postgresql+psycopg://postgres:PassW0rd@localhost:5432/database" # Replace with your database URL inside .env file

    # JWT
    SECRET_KEY: str = "insecure-dev-secret-change-me" # Replace with your secret key inside .env file
    SECRET_KEY_PREVIOUS: str | None = None
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # App
    ENVIRONMENT: Literal["development", "production"] = "development"
    DEBUG: bool = False
    APP_NAME: str = "The Vault"
    APP_VERSION: str = "1.0.0"

    # Set BITCOIN_NETWORK=testnet for development or mainnet for production.
    BITCOIN_NETWORK: Literal["testnet", "mainnet", "signet", "regtest"] = "testnet"
    BITCOIN_RPC_URL: str = "http://127.0.0.1:8332"
    BITCOIN_RPC_USER: str = ""
    BITCOIN_RPC_PASSWORD: str = ""
    BITCOIN_RPC_COOKIE_FILE: str | None = None
    BITCOIN_RPC_WALLET: str = "vault"
    BITCOIN_CLIENT_TEST_WALLET: str = "client-test-faucet"
    BITCOIN_MIN_CONFIRMATIONS: int = Field(default=6, ge=1)
    BITCOIN_BROADCAST_ENABLED: bool = False

    ALLOWED_ORIGINS: str = "http://localhost:3000"

    @property
    def allowed_origins_list(self) -> list[str]:
        """Parse ALLOWED_ORIGINS into a list — accepts comma-separated or JSON array."""
        import json
        v = self.ALLOWED_ORIGINS.strip()
        if not v:
            return ["http://localhost:3000"]
        if v.startswith("["):
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                pass
        return [origin.strip() for origin in v.split(",") if origin.strip()]
    

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Configs":
        """Refuse production startup with the built-in development JWT secret."""
        # production safeguard check
        if self.ENVIRONMENT.lower() == "production":
            env_path = Path(".env").resolve()
            errors = []
            
            if self.DEBUG is True:
                errors.append("  - DEBUG=true (DEBUG cannot be True in production)")

            if self.SECRET_KEY == "insecure-dev-secret-change-me":
                errors.append("  - SECRET_KEY is set to the default development value")

            if len(self.SECRET_KEY) < 32:
                errors.append("  - SECRET_KEY must be at least 32 characters long in production")

            if "localhost" in self.DATABASE_URL or "127.0.0.1" in self.DATABASE_URL:
                errors.append("  - DATABASE_URL must not point to localhost/127.0.0.1 in production")

            if "*" in self.ALLOWED_ORIGINS:
                errors.append("  - ALLOWED_ORIGINS must not use a wildcard ('*') in production")


            has_cookie = bool(self.BITCOIN_RPC_COOKIE_FILE)
            has_creds = bool(self.BITCOIN_RPC_USER and self.BITCOIN_RPC_PASSWORD)

            if not has_cookie and not has_creds:
                errors.append("  - Bitcoin RPC auth missing: provide either BITCOIN_RPC_COOKIE_FILE or both BITCOIN_RPC_USER and BITCOIN_RPC_PASSWORD")
            elif has_cookie and has_creds:
                errors.append("  - Bitcoin RPC auth conflict: configure ONLY cookie authentication OR credential pair, not both")
            elif has_cookie:
                cookie_path = Path(self.BITCOIN_RPC_COOKIE_FILE)
                if not cookie_path.exists():
                    errors.append(f"  - Bitcoin RPC cookie file not found: {cookie_path}")
                else:
                    try:
                        content = cookie_path.read_text(encoding="utf-8").strip()
                        username, sep, password = content.partition(":")
                        if not sep or not username or not password:
                            errors.append("  - Bitcoin RPC cookie file content is malformed")
                    except OSError:
                        errors.append(f"  - Bitcoin RPC cookie file is unreadable: {cookie_path}")

            rpc_url = urlsplit(self.BITCOIN_RPC_URL)
            if (
                rpc_url.scheme == "http"
                and rpc_url.hostname not in {"localhost", "127.0.0.1", "::1"}
            ):
                errors.append("  - Remote Bitcoin Core RPC must use HTTPS")

            # If static validation checks passed, perform a live auth/connectivity test against Bitcoin Core
            if not errors:
                try:
                    import asyncio
                    import aiohttp

                    async def test_rpc_connection() -> None:
                        auth = None
                        if has_cookie:
                            content = Path(self.BITCOIN_RPC_COOKIE_FILE).read_text(encoding="utf-8").strip()
                            u, _, p = content.partition(":")
                            auth = aiohttp.BasicAuth(u, p)
                        else:
                            auth = aiohttp.BasicAuth(self.BITCOIN_RPC_USER, self.BITCOIN_RPC_PASSWORD)

                        timeout = aiohttp.ClientTimeout(total=5)
                        async with aiohttp.ClientSession(auth=auth, timeout=timeout) as session:
                            async with session.post(
                                self.BITCOIN_RPC_URL.rstrip("/"),
                                json={"jsonrpc": "1.0", "id": "startup-test", "method": "getblockchaininfo", "params": []}
                            ) as response:
                                if response.status == 401:
                                    raise ValueError("Bitcoin Core RPC authentication failed (HTTP 401 Unauthorized)")
                                if response.status >= 500:
                                    raise ValueError(f"Bitcoin Core RPC returned server error HTTP {response.status}")
                                
                    asyncio.run(test_rpc_connection())
                except Exception as exc:
                    errors.append(f"  - Bitcoin RPC live connection check failed: {exc}")
               
            if self.BITCOIN_CLIENT_TEST_WALLET:
                errors.append("  - Cannot have 'BITCOIN_CLIENT_TEST_WALLET' while the enviroment are production")
                
            if errors:
                config_logger.error(
                    f'\nFile "{env_path}" has invalid production configurations:\n' +
                    "\n".join(errors)
                )
                os._exit(1)

        return self

@lru_cache
def get_config() -> Configs:
    return Configs()
