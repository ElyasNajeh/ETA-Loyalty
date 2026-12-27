from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.business_time import BUSINESS_ZONE
from app.features.analytics.metrics import change
from app.features.analytics.period import DateFilters, Preset, resolve


@pytest.mark.parametrize(
    ("preset", "start", "end", "previous_start", "previous_end"),
    [
        (Preset.TODAY, "2028-02-29", "2028-02-29", "2028-02-28", "2028-02-28"),
        (Preset.YESTERDAY, "2028-02-28", "2028-02-29", "2028-02-27", "2028-02-28"),
        (Preset.LAST_7_DAYS, "2028-02-23", "2028-02-29", "2028-02-16", "2028-02-22"),
        (Preset.LAST_30_DAYS, "2028-01-31", "2028-02-29", "2028-01-01", "2028-01-30"),
        (Preset.LAST_90_DAYS, "2027-12-02", "2028-02-29", "2027-09-03", "2027-12-01"),
        (Preset.LAST_12_MONTHS, "2027-03-01", "2028-02-29", "2026-03-01", "2027-02-28"),
        (Preset.THIS_MONTH, "2028-02-01", "2028-02-29", "2028-01-01", "2028-01-29"),
        (Preset.LAST_MONTH, "2028-01-01", "2028-02-01", "2027-12-01", "2028-01-01"),
        (Preset.LAST_3_MONTHS, "2027-12-01", "2028-02-29", "2027-09-01", "2027-11-29"),
        (Preset.LAST_6_MONTHS, "2027-09-01", "2028-02-29", "2027-03-01", "2027-08-29"),
        (Preset.THIS_YEAR, "2028-01-01", "2028-02-29", "2027-01-01", "2027-02-28"),
        (Preset.LAST_YEAR, "2027-01-01", "2028-01-01", "2026-01-01", "2027-01-01"),
    ],
)
def test_calendar_presets(preset, start, end, previous_start, previous_end):
    now = datetime(2028, 2, 29, 12, 53, tzinfo=BUSINESS_ZONE)
    period = resolve(DateFilters(preset=preset), now.astimezone(timezone.utc))
    for instant, expected in (
        (period.current.start, start),
        (period.current.end, end),
        (period.previous.start, previous_start),
        (period.previous.end, previous_end),
    ):
        assert instant.tzinfo == timezone.utc
        assert instant.astimezone(BUSINESS_ZONE).date() == date.fromisoformat(expected)
    assert period.current.end <= now


def test_custom_dst_bounds_and_unavailable_comparison():
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    dates = DateFilters(
        preset=Preset.CUSTOM_RANGE,
        start_date=date(2026, 10, 23),
        end_date=date(2026, 10, 25),
    )
    period = resolve(dates, now)
    assert period.current.end - period.current.start == timedelta(hours=73)
    assert period.previous.end == period.current.start
    assert period.previous.end - period.previous.start == timedelta(days=3)
    assert resolve(DateFilters(preset=Preset.ALL_TIME), now).previous is None
    assert change(2, 0).percentage is None
    assert change(25, 20).percentage == Decimal("25.00")
    for invalid in (
        {"preset": Preset.CUSTOM_RANGE},
        {"start_date": date(2026, 12, 20)},
        {
            "preset": Preset.CUSTOM_RANGE,
            "start_date": date(2026, 12, 20),
            "end_date": date(2026, 12, 19),
        },
    ):
        with pytest.raises(ValidationError):
            DateFilters(**invalid)
    with pytest.raises(HTTPException):
        resolve(
            DateFilters(
                preset=Preset.CUSTOM_RANGE,
                start_date=date(2027, 1, 1),
                end_date=date(2027, 1, 2),
            ),
            now,
        )
