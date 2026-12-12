"""Shared pytest fixtures and configuration for solaredge2mqtt tests."""

from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from solaredge2mqtt.core.events import EventBus


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Schedule slow tests first to reduce xdist stealwork tail latency.

    With ``pytest-xdist --dist=steal``, a small number of long-running tests are
    started immediately, while idle workers keep stealing short tests from busy
    workers. This avoids a late start of slow tests at the end of the run, which
    would otherwise extend total wall-clock time.
    """
    slow = []
    fast = []

    for item in items:
        if "slow" in item.keywords:
            slow.append(item)
        else:
            fast.append(item)

    items[:] = slow + fast


@pytest.fixture
def default_cache_dir(tmp_path: Path) -> Iterator[Path]:
    """Point the default forecast cache directory at a temporary one.

    The cachingdir validator creates the directory, so with the real default a
    test with the forecast enabled would create the running user's cache
    directory, or fail on /app/cache in a container that cannot write to /app.
    """
    directory = tmp_path / "cache"
    with (
        patch(
            "solaredge2mqtt.services.forecast.settings.CONTAINER_CACHE_DIR",
            str(directory),
        ),
        patch(
            "solaredge2mqtt.services.forecast.settings.platformdirs.user_cache_dir",
            return_value=str(directory),
        ),
    ):
        yield directory


@pytest.fixture
def event_bus():
    """Provide EventBus class access for tests that use classmethods."""
    return EventBus


@pytest.fixture(autouse=True)
def reset_event_bus_state():
    """Reset EventBus singleton state to avoid cross-test leakage."""
    EventBus._listeners = {}
    EventBus._subscribed_events = {}
    EventBus._tasks = set()
    EventBus._critical_error = None
    EventBus._listener_error_streaks = {}
    yield
    EventBus._listeners = {}
    EventBus._subscribed_events = {}
    EventBus._tasks = set()
    EventBus._critical_error = None
    EventBus._listener_error_streaks = {}


@pytest.fixture
def mock_event_bus():
    """Patch EventBus classmethods and expose a mock handle for assertions."""
    with (
        patch("solaredge2mqtt.core.events.EventBus.register") as register,
        patch("solaredge2mqtt.core.events.EventBus.subscribe") as subscribe,
        patch("solaredge2mqtt.core.events.EventBus.unsubscribe") as unsubscribe,
        patch("solaredge2mqtt.core.events.EventBus.unsubscribe_all") as unsubscribe_all,
        patch(
            "solaredge2mqtt.core.events.EventBus.emit", new_callable=AsyncMock
        ) as emit,
    ):
        bus = MagicMock()
        bus.register = register
        bus.subscribe = subscribe
        bus.unsubscribe = unsubscribe
        bus.unsubscribe_all = unsubscribe_all
        bus.emit = emit
        yield bus


@pytest.fixture
def sample_timestamp():
    """Provide a sample UTC timestamp for testing."""
    return datetime(2024, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def sample_mqtt_settings():
    """Provide sample MQTT settings for testing."""
    return {
        "broker": "localhost",
        "port": 1883,
        "username": "test_user",
        "password": "test_password",
        "client_id": "test_client",
        "topic_prefix": "solaredge",
    }


@pytest.fixture
def sample_storage_settings():
    """Provide sample storage settings for testing."""
    return {
        "enable": True,
        "filename": "test.db",
        "retention_months": 0,
        "retention_raw": 25,
    }


@pytest.fixture
def sample_modbus_settings():
    """Provide sample Modbus settings for testing."""
    return {
        "host": "192.168.1.100",  # noqa: S1313
        "port": 1502,
        "unit": 1,
        "timeout": 5,
    }
