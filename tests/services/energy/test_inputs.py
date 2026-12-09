import json
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from solaredge2mqtt.services.energy.inputs import MAX_PRICE_ENTRIES, PriceInput


class TestPriceInput:
    def test_single_object_becomes_one_entry(self):
        parsed = PriceInput.model_validate({"consumption": 0.31})

        assert len(parsed.entries) == 1
        assert parsed.entries[0].consumption == pytest.approx(0.31)
        assert parsed.entries[0].start is None

    def test_list_becomes_entries(self):
        parsed = PriceInput.model_validate(
            [
                {"start": "2026-12-09T13:00:00+01:00", "consumption": 0.31},
                {"start": "2026-12-09T14:00:00+01:00", "delivery": 0.05},
            ]
        )

        assert [entry.start for entry in parsed.entries] == [
            datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc),
        ]
        assert parsed.entries[1].delivery == pytest.approx(0.05)

    def test_entries_mapping_is_accepted(self):
        parsed = PriceInput.model_validate({"entries": [{"delivery": 0.05}]})

        assert parsed.entries[0].delivery == pytest.approx(0.05)

    @pytest.mark.parametrize(
        "payload",
        [
            {"start": "2026-12-09T13:00:00+01:00"},
            {"consumption": 0.31, "price": 0.31},
            [],
            [{"consumption": 0.31}] * (MAX_PRICE_ENTRIES + 1),
            "0.31",
            {"consumption": float("nan")},
            {"delivery": float("inf")},
            {"consumption": float("-inf")},
        ],
    )
    def test_invalid_payloads_are_rejected(self, payload):
        with pytest.raises(ValidationError):
            PriceInput.model_validate(payload)

    def test_nan_from_json_is_rejected(self):
        with pytest.raises(ValidationError):
            PriceInput.model_validate(json.loads('{"consumption": NaN}'))
