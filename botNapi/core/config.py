from functools import lru_cache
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

@lru_cache
def get_config() -> Configs:
    return Configs()