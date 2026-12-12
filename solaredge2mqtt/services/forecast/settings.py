from os import chmod, getenv
from pathlib import Path

import platformdirs
from pydantic import BaseModel, Field, ValidationInfo, field_validator

from solaredge2mqtt.core.logging import logger

CONTAINER_CACHE_DIR = "/app/cache"


def _get_default_cache_dir() -> str:
    """
    Get the default cache directory for forecast data.

    Returns /app/cache in Docker containers, otherwise uses platformdirs.
    The image sets DOCKER_CONTAINER=true, so that is checked first; the
    /.dockerenv file only covers containers started from other images on
    Docker Engine, as containerd and Podman do not create it.
    """
    if getenv("DOCKER_CONTAINER") == "true" or Path("/.dockerenv").exists():
        return CONTAINER_CACHE_DIR

    # Use platform-specific user cache directory
    return str(Path(platformdirs.user_cache_dir("se2mqtt_forecast")))


class ForecastSettings(BaseModel):
    enable: bool = Field(default=False)
    hyperparametertuning: bool = Field(default=False)
    training_interval_hours: int = Field(default=0, ge=0)
    hyperparametertuning_interval_days: int = Field(default=7, ge=0)
    cachingdir: str | None = Field(
        default_factory=_get_default_cache_dir, validate_default=True
    )
    cache_size_limit_mb: int = Field(default=512, ge=1)
    retain: bool = Field(default=False)
    battery_target_soc: float = Field(default=98.0, ge=0, le=100)
    battery_charge_efficiency: float = Field(default=0.92, gt=0, le=1)
    production_threshold_wh: float = Field(default=500.0, ge=0)

    @property
    def is_configured(self) -> bool:
        return self.enable

    @property
    def is_caching_enabled(self) -> bool:
        return self.cachingdir is not None

    @field_validator("cachingdir")
    def ensure_secure_cache(cls, v: str | None, info: ValidationInfo) -> str | None:
        if not info.data.get("enable", False) or v is None:
            return None

        path = Path(v).resolve()

        logger.info(f"Using forecast cache directory: {path}")

        try:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            chmod(path, 0o700)
        except OSError as error:
            raise ValueError(
                f"Cache directory {path} cannot be created or restricted to 0700 "
                f"({error.strerror}). It must be owned by the service user: "
                "change its ownership or set cachingdir to a directory the "
                "service user owns"
            ) from error

        if path.stat().st_mode & 0o077:
            raise ValueError(f"Insecure cache directory permissions: {path}")

        return str(path)
