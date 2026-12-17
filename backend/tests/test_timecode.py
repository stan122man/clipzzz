from __future__ import annotations

import pytest

from backend.app.domain import ValidationError, ass_timestamp, ms_to_seconds, seconds_to_ms


def test_time_conversions_round_half_up():
    assert seconds_to_ms(1.2345) == 1235
    assert seconds_to_ms("0.0005") == 1
    assert ms_to_seconds(1235) == 1.235
    assert ass_timestamp(3661.239) == "1:01:01.24"


@pytest.mark.parametrize("value", [-1, float("inf"), float("nan")])
def test_invalid_seconds(value):
    with pytest.raises(ValidationError):
        seconds_to_ms(value)
