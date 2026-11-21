from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Configs(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ------- discord -------
    BOT_TOKEN: str = "NO TOKEN HERE"
    APP_ID: int = 123456

    # ------- website -------
    # Database
    DATABASE_URL: str = "postgresql+psycopg://postgres:PassW0rd@localhost:5432/database" # Replace with your database URL inside .env file

    # JWT
    SECRET_KEY: str = "insecure-dev-secret-change-me" # Replace with your secret key inside .env file
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # App
    ENVIRONMENT: str = "development"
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

    # ------- control -------
    BOT_ENABLED: bool = False
    API_ENABLED: bool = False
    DATABASE_ENABLED: bool = False

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Configs":
        """Refuse production startup with the built-in development JWT secret."""
        if self.ENVIRONMENT == "production" and (
            self.SECRET_KEY == "insecure-dev-secret-change-me"
            or len(self.SECRET_KEY) < 32
        ):
            raise ValueError(
                "Production requires a SECRET_KEY with at least 32 characters"
            )

        rpc_url = urlsplit(self.BITCOIN_RPC_URL)
        if (
            rpc_url.scheme == "http"
            and rpc_url.hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("Remote Bitcoin Core RPC must use HTTPS")
        return self


@lru_cache
def get_config() -> Configs:
    return Configs()
