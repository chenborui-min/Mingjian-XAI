import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MINGJIAN_", env_file=".env", extra="ignore")
    root: Path = Path(__file__).resolve().parents[3]
    database_url: str = "sqlite:///.runtime/mingjian.db"
    executor: str = "local"
    broker_url: str = "redis://127.0.0.1:6379/0"
    broker_key_prefix: str = "mingjian:"
    host: str = "127.0.0.1"
    port: int = 8181
    cookie_secure: bool = False
    session_hours: int = 12
    lease_seconds: int = 900
    training_device: str = "auto"
    max_upload_bytes: int = 12 * 1024 * 1024
    allowed_origins: list[str] = [
        "http://127.0.0.1:8181",
        "http://localhost:8181",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ]

    def prepare(self) -> None:
        self.root = self.root.resolve()
        for name in (".runtime", ".runtime/logs", "data/raw", "data/processed", "artifacts", ".cache"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        for key, folder in {
            "MPLCONFIGDIR": "matplotlib",
            "NUMBA_CACHE_DIR": "numba",
            "TORCH_HOME": "torch",
            "XDG_CACHE_HOME": "xdg",
        }.items():
            os.environ.setdefault(key, str(self.root / ".cache" / folder))

    @property
    def resolved_database_url(self) -> str:
        if self.database_url.startswith("sqlite:///"):
            path = self.database_url.removeprefix("sqlite:///")
            if path != ":memory:" and not Path(path).is_absolute():
                return "sqlite:///" + (self.root / path).as_posix()
        return self.database_url


@lru_cache
def settings() -> Settings:
    result = Settings()
    result.prepare()
    return result
