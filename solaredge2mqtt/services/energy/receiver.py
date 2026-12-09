from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from tzlocal import get_localzone_name

from solaredge2mqtt.core.events import EventBus
from solaredge2mqtt.core.logging import logger
from solaredge2mqtt.core.storage.models import Point
from solaredge2mqtt.core.storage.periods import from_epoch
from solaredge2mqtt.core.storage.queries import PRICE_MEASUREMENT, PRICE_SLOT_SECONDS
from solaredge2mqtt.services.energy.events import (
    PriceReceivedEvent,
    PriceSubscribeEvent,
)

if TYPE_CHECKING:
    from solaredge2mqtt.core.storage import StorageService
    from solaredge2mqtt.services.energy.inputs import PriceEntryInput

PRICES_TOPIC = "prices/set"


class PriceReceiver:
    def __init__(self, storage: StorageService, tz: tzinfo | None = None) -> None:
        self.storage: StorageService = storage
        self.tz: tzinfo = tz or ZoneInfo(get_localzone_name())

        EventBus.register(self)

    async def async_init(self) -> None:
        await EventBus.emit(PriceSubscribeEvent(PRICES_TOPIC))

    @EventBus.subscribe(PriceReceivedEvent)
    async def store_prices(self, event: PriceReceivedEvent) -> None:
        now = datetime.now(tz=timezone.utc)
        points = [self._point(entry, now) for entry in event.input.entries]

        await self.storage.write_points(points)

        logger.info(
            "Received {count} prices starting at {start}",
            count=len(points),
            start=datetime.fromtimestamp(
                min(point.epoch_seconds() for point in points), tz=self.tz
            ),
        )

    def _point(self, entry: PriceEntryInput, now: datetime) -> Point:
        start = entry.start or now
        if start.tzinfo is None:
            start = start.replace(tzinfo=self.tz)

        slot = int(start.timestamp()) // PRICE_SLOT_SECONDS * PRICE_SLOT_SECONDS
        point = Point(PRICE_MEASUREMENT).time(from_epoch(slot))

        if entry.consumption is not None:
            point.field("consumption", entry.consumption)

        if entry.delivery is not None:
            point.field("delivery", entry.delivery)

        return point
