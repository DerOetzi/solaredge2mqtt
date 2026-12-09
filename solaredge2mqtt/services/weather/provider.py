from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from aiohttp import ClientResponseError

from solaredge2mqtt.core.exceptions import InvalidDataException
from solaredge2mqtt.core.logging import logger
from solaredge2mqtt.services.http_async import HTTPClientAsync
from solaredge2mqtt.services.weather.result import WeatherResult

if TYPE_CHECKING:
    from solaredge2mqtt.core.settings.models import LocationSettings
    from solaredge2mqtt.services.weather.settings import WeatherSettings


class WeatherProviderClient(HTTPClientAsync, ABC):
    PROVIDER_LABEL: ClassVar[str]

    URL: ClassVar[str]

    REQUEST_TIMEOUT: ClassVar[int] = 7

    STATUS_MESSAGES: ClassVar[dict[int, str]] = {}

    def __init__(self, location: LocationSettings, settings: WeatherSettings) -> None:
        super().__init__(f"Weather API ({self.PROVIDER_LABEL})")

        self.location = location
        self.settings = settings

    @abstractmethod
    def request_params(self) -> dict[str, str | int | float]: ...  # pragma: no cover

    @abstractmethod
    def translate(
        self, answer: dict[str, Any]
    ) -> WeatherResult: ...  # pragma: no cover

    async def get_weather(self) -> WeatherResult:
        answer = await self._request(self.request_params())

        try:
            return self.translate(answer)
        except ValueError as error:
            raise InvalidDataException(
                f"Invalid weather data from {self.PROVIDER_LABEL}: {error}"
            ) from error

    async def _request(self, params: dict[str, str | int | float]) -> dict[str, Any]:
        try:
            logger.info(f"Reading weather data from {self.PROVIDER_LABEL}")

            async with asyncio.timeout(self.REQUEST_TIMEOUT):
                answer = await self._get(self.URL, params=params)
            logger.trace(answer)
        except ClientResponseError as error:
            error_msg = self.STATUS_MESSAGES.get(
                error.status,
                f"Unable to read weather data from {self.PROVIDER_LABEL} "
                f"(HTTP {error.status})",
            )
            raise InvalidDataException(error_msg) from error
        except asyncio.TimeoutError as error:
            raise InvalidDataException(
                f"Unable to read weather data from {self.PROVIDER_LABEL} (timeout)"
            ) from error

        if not isinstance(answer, dict):
            raise InvalidDataException(
                f"Unable to read weather data from {self.PROVIDER_LABEL}"
            )

        return answer
