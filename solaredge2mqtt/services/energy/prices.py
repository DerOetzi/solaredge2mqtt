from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo

from tzlocal import get_localzone_name

from solaredge2mqtt.core.logging import logger
from solaredge2mqtt.services.energy.settings import WEEKDAYS

if TYPE_CHECKING:
    from solaredge2mqtt.services.energy.settings import (
        PriceScheduleEntry,
        PriceSettings,
    )


Direction = Literal["consumption", "delivery"]


class PriceResolver:
    def __init__(
        self,
        settings: PriceSettings,
        tz: tzinfo | None = None,
        received: dict[str, list[tuple[int, float]]] | None = None,
    ) -> None:
        self.settings: PriceSettings = settings
        self.tz: tzinfo = tz or ZoneInfo(get_localzone_name())
        self.received: dict[str, list[tuple[int, float]]] = received or {}
        self._reported_stale: set[tuple[str, int]] = set()

    @property
    def is_configured(self) -> bool:
        return self.settings.is_configured

    @property
    def receives_mqtt(self) -> bool:
        return self.settings.mqtt.enable

    def with_received(self, prices: Iterable[tuple[str, int, float]]) -> PriceResolver:
        received: dict[str, list[tuple[int, float]]] = {}
        for direction, timestamp, price in prices:
            received.setdefault(direction, []).append((timestamp, price))

        for points in received.values():
            points.sort()

        return PriceResolver(self.settings, self.tz, received)

    def consumption_at(self, timestamp: int) -> float:
        return self._price_at(timestamp, "consumption", self.settings.price_in)

    def delivery_at(self, timestamp: int) -> float:
        return self._price_at(timestamp, "delivery", self.settings.price_out)

    def _price_at(
        self,
        timestamp: int,
        direction: Direction,
        fallback: float,
    ) -> float:
        received = self._received_at(timestamp, direction)
        if received is not None:
            return received

        local = datetime.fromtimestamp(timestamp, tz=self.tz)

        for entry in self.settings.schedule:
            price = getattr(entry, direction)
            if price is not None and _matches(entry, local):
                return price

        return fallback

    def _received_at(self, timestamp: int, direction: Direction) -> float | None:
        points = self.received.get(direction, [])
        index = bisect_right(points, timestamp, key=lambda point: point[0])
        if index == 0:
            return None

        start, price = points[index - 1]
        if timestamp - start < self.settings.mqtt.max_age_seconds:
            return price

        if (direction, start) not in self._reported_stale:
            self._reported_stale.add((direction, start))
            logger.warning(
                "Received {direction} price from {start} is older than {max_age} "
                "minutes, using the configured price instead",
                direction=direction,
                start=datetime.fromtimestamp(start, tz=self.tz),
                max_age=self.settings.mqtt.max_age,
            )

        return None


def _matches(entry: PriceScheduleEntry, local: datetime) -> bool:
    minute = local.hour * 60 + local.minute

    if entry.wraps_midnight and minute < entry.end_minute:
        day = local - timedelta(days=1)
    elif entry.start_minute <= minute and (
        entry.wraps_midnight or minute < entry.end_minute
    ):
        day = local
    else:
        return False

    if entry.months and day.month not in entry.months:
        return False

    return not entry.weekdays or WEEKDAYS[day.weekday()] in entry.weekdays
