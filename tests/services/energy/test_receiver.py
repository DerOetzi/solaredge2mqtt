from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from solaredge2mqtt.core.storage.queries import PRICE_MEASUREMENT
from solaredge2mqtt.services.energy.events import (
    PriceReceivedEvent,
    PriceSubscribeEvent,
)
from solaredge2mqtt.services.energy.inputs import PriceInput
from solaredge2mqtt.services.energy.receiver import PRICES_TOPIC, PriceReceiver

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def storage():
    storage = MagicMock()
    storage.write_points = AsyncMock()
    return storage


@pytest.fixture
def receiver(storage):
    with patch("solaredge2mqtt.services.energy.receiver.EventBus"):
        return PriceReceiver(storage, tz=BERLIN)


def received(payload) -> PriceReceivedEvent:
    return PriceReceivedEvent(
        f"solaredge/{PRICES_TOPIC}", PriceInput.model_validate(payload)
    )


def written(storage):
    return storage.write_points.await_args.args[0]


class TestPriceReceiver:
    @pytest.mark.asyncio
    async def test_async_init_subscribes_the_price_topic(self, receiver):
        with patch(
            "solaredge2mqtt.services.energy.receiver.EventBus.emit", new=AsyncMock()
        ) as emit:
            await receiver.async_init()

        event = emit.await_args_list[0].args[0]
        assert isinstance(event, PriceSubscribeEvent)
        assert event.topic == PRICES_TOPIC

    @pytest.mark.asyncio
    async def test_start_is_rounded_down_to_the_slot(self, receiver, storage):
        await receiver.store_prices(
            received({"start": "2026-12-09T13:07:00+01:00", "consumption": 0.31})
        )

        point = written(storage)[0]
        assert point.measurement == PRICE_MEASUREMENT
        assert point.timestamp == datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        assert point.fields == {"consumption": 0.31}

    @pytest.mark.asyncio
    async def test_start_without_offset_is_local_time(self, receiver, storage):
        await receiver.store_prices(
            received({"start": "2026-07-01T13:00:00", "delivery": 0.05})
        )

        point = written(storage)[0]
        assert point.timestamp == datetime(2026, 7, 1, 11, 0, tzinfo=timezone.utc)
        assert point.fields == {"delivery": 0.05}

    @pytest.mark.asyncio
    async def test_missing_start_uses_the_current_slot(self, receiver, storage):
        now = datetime(2026, 12, 9, 12, 52, 30, tzinfo=timezone.utc)
        with patch("solaredge2mqtt.services.energy.receiver.datetime") as clock:
            clock.now.return_value = now
            clock.fromtimestamp = datetime.fromtimestamp
            await receiver.store_prices(
                received({"consumption": 0.31, "delivery": 0.05})
            )

        point = written(storage)[0]
        assert point.timestamp == datetime(2026, 12, 9, 12, 45, tzinfo=timezone.utc)
        assert point.fields == {"consumption": 0.31, "delivery": 0.05}

    @pytest.mark.asyncio
    async def test_day_ahead_list_is_stored_in_one_write(self, receiver, storage):
        await receiver.store_prices(
            received(
                [
                    {"start": f"2026-12-10T{hour:02d}:00:00+01:00", "consumption": 0.3}
                    for hour in range(24)
                ]
            )
        )

        storage.write_points.assert_awaited_once()
        assert len(written(storage)) == 24
