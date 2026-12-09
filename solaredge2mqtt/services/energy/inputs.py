from __future__ import annotations

from datetime import datetime
from typing import Any, Self

from pydantic import Field, model_validator

from solaredge2mqtt.core.models import BaseInputField

MAX_PRICE_ENTRIES = 400


class PriceEntryInput(BaseInputField):
    start: datetime | None = Field(default=None)
    consumption: float | None = Field(default=None, allow_inf_nan=False)
    delivery: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def require_price(self) -> Self:
        if self.consumption is None and self.delivery is None:
            raise ValueError("A price entry needs consumption or delivery")

        return self


class PriceInput(BaseInputField):
    entries: list[PriceEntryInput] = Field(min_length=1, max_length=MAX_PRICE_ENTRIES)

    @model_validator(mode="before")
    @classmethod
    def wrap_entries(cls, value: Any) -> Any:
        if isinstance(value, list):
            return {"entries": value}

        if isinstance(value, dict) and "entries" not in value:
            return {"entries": [value]}

        return value
