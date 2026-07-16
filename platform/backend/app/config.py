"""Application configuration via environment and YAML files."""

from pathlib import Path
from pydantic_settings import BaseSettings
import yaml


class Settings(BaseSettings):
    app_name: str = "Desense Test Tool"
    debug: bool = True
    database_url: str = "sqlite:///./desense_test.db"
    config_dir: str = str(Path(__file__).parent.parent.parent / "config")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()


def load_yaml_config(filename: str) -> dict:
    """Load a YAML configuration file from the config directory."""
    path = Path(settings.config_dir) / filename
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}
