from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
# written by npm run deploy:local in contracts/
DEFAULT_DEPLOYMENT_FILE = Path(__file__).resolve().parents[2] / "contracts" / "deployments" / "localhost.json"


class Settings(BaseSettings):
    # values come from environment variables first, then backend/.env
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore", env_ignore_empty=True)

    database_url: str | None = None
    test_database_url: str | None = None
    chain_rpc_url: str = "http://127.0.0.1:8545"
    deployment_file: Path = DEFAULT_DEPLOYMENT_FILE


def get_settings() -> Settings:
    return Settings()
