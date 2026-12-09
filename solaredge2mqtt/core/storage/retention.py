from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from solaredge2mqtt.core.logging import logger
from solaredge2mqtt.core.storage.aggregation import AGGREGATION_LOOKBACK_HOURS
from solaredge2mqtt.core.storage.periods import add_months, hour_start, month_start
from solaredge2mqtt.core.storage.queries import (
    DELETE_POINTS_BEFORE,
    PRICE_MEASUREMENT,
)

if TYPE_CHECKING:
    from solaredge2mqtt.core.storage import StorageService

RAW_MEASUREMENTS = ("powerflow_raw", "battery_raw")

LAST_RETENTION_RUN_KEY = "last_retention_run"

RETENTION_INTERVAL_SECONDS = 86400

VACUUM_PAGES = 2000


async def apply_raw_retention(
    storage: StorageService, now: datetime | None = None
) -> int:
    moment = now or datetime.now(tz=timezone.utc)
    hour = hour_start(moment)
    cutoff = int((hour - timedelta(hours=storage.settings.retention_raw)).timestamp())
    price_cutoff = min(
        cutoff,
        int((hour - timedelta(hours=AGGREGATION_LOOKBACK_HOURS)).timestamp())
        - storage.prices.settings.mqtt.max_age_seconds,
    )

    cutoffs = {measurement: cutoff for measurement in RAW_MEASUREMENTS}
    cutoffs[PRICE_MEASUREMENT] = price_cutoff

    deleted = 0
    for measurement, limit in cutoffs.items():
        for series_id in await storage.series_ids(measurement):
            deleted += await storage.execute_write(
                DELETE_POINTS_BEFORE, {"series_id": series_id, "cutoff": limit}
            )

    if deleted:
        logger.debug(f"Removed {deleted} raw points older than {cutoff}")

    return deleted


async def maybe_apply_long_retention(
    storage: StorageService, now: datetime | None = None
) -> int:
    if storage.settings.retention_months == 0:
        return 0

    moment = now or datetime.now(tz=timezone.utc)
    timestamp = int(moment.timestamp())

    last_run = await storage.read_meta(LAST_RETENTION_RUN_KEY)
    if last_run is not None and timestamp - int(last_run) < RETENTION_INTERVAL_SECONDS:
        return 0

    limit = add_months(month_start(moment), -storage.settings.retention_months)
    cutoff = int(limit.timestamp())

    deleted = 0
    for series_id in await storage.all_series_ids():
        deleted += await storage.execute_write(
            DELETE_POINTS_BEFORE, {"series_id": series_id, "cutoff": cutoff}
        )

    await storage.write_meta(LAST_RETENTION_RUN_KEY, str(timestamp))

    if deleted:
        logger.info(f"Applied retention, removed {deleted} points older than {limit}")

    await run_maintenance(storage)

    return deleted


async def run_maintenance(storage: StorageService) -> None:
    await storage.execute_write(f"PRAGMA incremental_vacuum({VACUUM_PAGES})")
    await storage.execute_write("PRAGMA wal_checkpoint(TRUNCATE)")
    await storage.execute_write("PRAGMA optimize")
