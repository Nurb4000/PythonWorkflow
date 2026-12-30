"""Engine finding 12: delay bounds, templated seconds and cron parsing.

Before: DelayExecutor/ProgrammableDelayExecutor slept any duration, raised
TypeError when ``seconds`` arrived as a templated string, and the cron delay
ignored day/month fields while treating ``*/N`` and ranges as 0. Now delays
are coerced and capped, and cron waits for the real next matching time.
"""
from datetime import datetime, timezone

import pytest

from app.services import step_executors as se
from app.services.step_executors import (
    DelayExecutor,
    ProgrammableDelayExecutor,
    _coerce_delay_seconds,
    _next_cron_occurrence,
    _parse_cron_field,
    _parse_cron_field_set,
)


@pytest.mark.asyncio
async def test_delay_accepts_numeric_string(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(se.asyncio, "sleep", fake_sleep)
    result = await DelayExecutor().execute({}, {"seconds": "2.5"})
    assert result["delayed_by"] == 2.5
    assert slept == [2.5]


@pytest.mark.asyncio
async def test_delay_rejects_unresolved_template_string():
    with pytest.raises(ValueError, match="must be a number"):
        await DelayExecutor().execute({}, {"seconds": "{{ input.wait }}"})


@pytest.mark.asyncio
async def test_delay_rejects_negative_and_oversized_values():
    with pytest.raises(ValueError, match="negative"):
        await DelayExecutor().execute({}, {"seconds": -5})
    with pytest.raises(ValueError, match="exceeds the maximum"):
        await DelayExecutor().execute({}, {"seconds": se.MAX_DELAY_SECONDS + 1})
    with pytest.raises(ValueError, match="finite"):
        await DelayExecutor().execute({}, {"seconds": float("nan")})


@pytest.mark.asyncio
async def test_programmable_delay_seconds_validated_and_bounded(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(se.asyncio, "sleep", fake_sleep)
    result = await ProgrammableDelayExecutor().execute(
        {}, {"delay_type": "seconds", "seconds": "0.25"}
    )
    assert result["delayed_by"] == 0.25
    assert slept == [0.25]
    with pytest.raises(ValueError):
        await ProgrammableDelayExecutor().execute(
            {}, {"delay_type": "seconds", "seconds": "not-a-number"}
        )
    with pytest.raises(ValueError, match="exceeds the maximum"):
        await ProgrammableDelayExecutor().execute(
            {}, {"delay_type": "seconds", "seconds": 999999}
        )


def test_coerce_delay_seconds_cases():
    assert _coerce_delay_seconds(0) == 0
    assert _coerce_delay_seconds(" 7 ") == 7
    with pytest.raises(ValueError):
        _coerce_delay_seconds(True)
    with pytest.raises(ValueError):
        _coerce_delay_seconds(None)


def test_cron_field_set_supports_steps_ranges_and_lists():
    assert _parse_cron_field_set("*/15", "minute", 0, 59) == {0, 15, 30, 45}
    assert _parse_cron_field_set("9-17", "hour", 0, 23) == set(range(9, 18))
    assert _parse_cron_field_set("1,3,5", "day", 1, 31) == {1, 3, 5}
    assert _parse_cron_field_set("1-5/2", "day_of_week", 0, 7) == {1, 3, 5}
    # Backward-compatible helper returns the lowest matched value, not 0.
    assert _parse_cron_field("*/15", "minute", 0, 59) == 0
    assert _parse_cron_field("9-17", "hour", 0, 23) == 9
    with pytest.raises(ValueError):
        _parse_cron_field_set("*/0", "minute", 0, 59)
    with pytest.raises(ValueError):
        _parse_cron_field_set("61", "minute", 0, 59)


def test_next_cron_occurrence_honours_day_and_month():
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    target = _next_cron_occurrence("0 0 1 1 *", now)
    assert target == datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)
    target2 = _next_cron_occurrence("30 8 20 6 *", now)
    assert target2 == datetime(2026, 6, 20, 8, 30, tzinfo=timezone.utc)


def test_next_cron_occurrence_weekdays_and_steps():
    # Friday 2026-06-19 18:00 UTC; weekdays Mon-Fri at 09:00 -> Monday 09:00.
    friday = datetime(2026, 6, 19, 18, 0, tzinfo=timezone.utc)
    target = _next_cron_occurrence("0 9 * * 1-5", friday)
    assert target == datetime(2026, 6, 22, 9, 0, tzinfo=timezone.utc)
    # */15 minutes after 10:07 -> 10:15.
    t = _next_cron_occurrence("*/15 * * * *", datetime(2026, 6, 15, 10, 7, tzinfo=timezone.utc))
    assert t == datetime(2026, 6, 15, 10, 15, tzinfo=timezone.utc)
    # Sunday as 0 and as 7 are the same day.
    s0 = _next_cron_occurrence("0 12 * * 0", datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    s7 = _next_cron_occurrence("0 12 * * 7", datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    assert s0 == s7 == datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_cron_delay_sleeps_until_next_matching_minute(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(se.asyncio, "sleep", fake_sleep)
    result = await ProgrammableDelayExecutor().execute(
        {}, {"delay_type": "cron", "cron_expression": "* * * * *"}
    )
    assert result["delay_type"] == "cron"
    assert 0 < result["delayed_by"] <= 60
    assert len(slept) == 1
    assert slept[0] == pytest.approx(result["delayed_by"], abs=1.0)
    assert "next_run_at" in result


@pytest.mark.asyncio
async def test_cron_delay_rejects_bad_expression():
    with pytest.raises(ValueError, match="5 fields"):
        await ProgrammableDelayExecutor().execute(
            {}, {"delay_type": "cron", "cron_expression": "* * *"}
        )
    with pytest.raises(ValueError):
        await ProgrammableDelayExecutor().execute(
            {}, {"delay_type": "cron", "cron_expression": "99 * * * *"}
        )
