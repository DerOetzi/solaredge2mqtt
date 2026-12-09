from __future__ import annotations

from datetime import datetime, timezone

import aiosqlite

from solaredge2mqtt.core.exceptions import ConfigurationException
from solaredge2mqtt.core.logging import logger

SCHEMA_VERSION = 2

CREATE_SCHEMA_VERSION = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER NOT NULL,
    applied_at INTEGER NOT NULL
)
"""

CREATE_META = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) WITHOUT ROWID
"""

CREATE_SERIES = """
CREATE TABLE IF NOT EXISTS series (
    series_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    measurement TEXT NOT NULL,
    field       TEXT NOT NULL,
    tags        TEXT NOT NULL DEFAULT '',
    UNIQUE (measurement, field, tags)
)
"""

CREATE_SERIES_INDEX = """
CREATE INDEX IF NOT EXISTS idx_series_measurement ON series (measurement, field)
"""

CREATE_SERIES_TAG = """
CREATE TABLE IF NOT EXISTS series_tag (
    series_id INTEGER NOT NULL REFERENCES series(series_id) ON DELETE CASCADE,
    tag_key   TEXT NOT NULL,
    tag_value TEXT NOT NULL,
    PRIMARY KEY (series_id, tag_key)
) WITHOUT ROWID
"""

CREATE_SERIES_TAG_INDEX = """
CREATE INDEX IF NOT EXISTS idx_series_tag_lookup
    ON series_tag (tag_key, tag_value, series_id)
"""

CREATE_POINT = """
CREATE TABLE IF NOT EXISTS point (
    series_id INTEGER NOT NULL REFERENCES series(series_id) ON DELETE CASCADE,
    ts        INTEGER NOT NULL,
    value             ,
    PRIMARY KEY (series_id, ts)
) WITHOUT ROWID
"""

RENAME_INVERTER_PV_PRODUCTION = """
UPDATE series SET field = 'inverter_pv_ac_output'
WHERE field = 'inverter_pv_production'
"""

RENAME_INVERTER_BATTERY_PRODUCTION = """
UPDATE series SET field = 'inverter_battery_ac_output'
WHERE field = 'inverter_battery_production'
"""

_IS_CUMULATED = "(',' || {series}.tags || ',') LIKE '%,unit=cumulated,%'"

_UNTAGGED = "TRIM(REPLACE(',' || {series}.tags || ',', ',unit=cumulated,', ','), ',')"

MERGE_CUMULATED_POINTS = f"""
INSERT INTO point (series_id, ts, value)
SELECT target.series_id, p.ts, p.value
FROM series AS source
JOIN series AS target
    ON target.measurement = source.measurement
    AND target.field = source.field
    AND target.tags = {_UNTAGGED.format(series="source")}
JOIN point AS p ON p.series_id = source.series_id
WHERE {_IS_CUMULATED.format(series="source")}
ON CONFLICT (series_id, ts) DO NOTHING
"""

DELETE_MERGED_CUMULATED_SERIES = f"""
DELETE FROM series
WHERE {_IS_CUMULATED.format(series="series")}
  AND EXISTS (
      SELECT 1 FROM series AS target
      WHERE target.measurement = series.measurement
        AND target.field = series.field
        AND target.tags = {_UNTAGGED.format(series="series")}
  )
"""

UNTAG_CUMULATED_SERIES = f"""
UPDATE series
SET tags = {_UNTAGGED.format(series="series")}
WHERE {_IS_CUMULATED.format(series="series")}
"""

DELETE_CUMULATED_TAGS = """
DELETE FROM series_tag WHERE tag_key = 'unit' AND tag_value = 'cumulated'
"""

MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        CREATE_SCHEMA_VERSION,
        CREATE_META,
        CREATE_SERIES,
        CREATE_SERIES_INDEX,
        CREATE_SERIES_TAG,
        CREATE_SERIES_TAG_INDEX,
        CREATE_POINT,
    ),
    2: (
        RENAME_INVERTER_PV_PRODUCTION,
        RENAME_INVERTER_BATTERY_PRODUCTION,
        MERGE_CUMULATED_POINTS,
        DELETE_MERGED_CUMULATED_SERIES,
        UNTAG_CUMULATED_SERIES,
        DELETE_CUMULATED_TAGS,
    ),
}


async def read_schema_version(connection: aiosqlite.Connection) -> int:
    async with connection.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name = 'schema_version'"
    ) as cursor:
        if await cursor.fetchone() is None:
            return 0

    async with connection.execute("SELECT MAX(version) FROM schema_version") as cursor:
        row = await cursor.fetchone()

    if row is None or row[0] is None:
        return 0

    return int(row[0])


async def migrate(connection: aiosqlite.Connection) -> int:
    current = await read_schema_version(connection)

    if current > SCHEMA_VERSION:
        raise ConfigurationException(
            "storage",
            f"Database schema version {current} is newer than the supported "
            f"version {SCHEMA_VERSION}. Downgrading is not supported.",
        )

    for version in range(current + 1, SCHEMA_VERSION + 1):
        logger.info(f"Applying storage schema migration {version}")
        await _apply_migration(connection, version)

    return SCHEMA_VERSION


async def _apply_migration(connection: aiosqlite.Connection, version: int) -> None:
    await connection.execute("BEGIN IMMEDIATE")

    try:
        for statement in MIGRATIONS[version]:
            await connection.execute(statement)

        await connection.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (version, int(datetime.now(tz=timezone.utc).timestamp())),
        )
    except BaseException:
        await connection.execute("ROLLBACK")
        raise

    await connection.execute("COMMIT")
