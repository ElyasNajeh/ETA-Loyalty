from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from enum import StrEnum
from typing import Literal, Self

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, model_validator

from app.core.business_time import BUSINESS_ZONE


class Preset(StrEnum):
    TODAY = "TODAY"
    YESTERDAY = "YESTERDAY"
    LAST_7_DAYS = "LAST_7_DAYS"
    LAST_30_DAYS = "LAST_30_DAYS"
    LAST_90_DAYS = "LAST_90_DAYS"
    THIS_MONTH = "THIS_MONTH"
    LAST_MONTH = "LAST_MONTH"
    LAST_3_MONTHS = "LAST_3_MONTHS"
    LAST_6_MONTHS = "LAST_6_MONTHS"
    LAST_12_MONTHS = "LAST_12_MONTHS"
    THIS_YEAR = "THIS_YEAR"
    LAST_YEAR = "LAST_YEAR"
    ALL_TIME = "ALL_TIME"
    CUSTOM_RANGE = "CUSTOM_RANGE"


class DateFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preset: Preset = Preset.LAST_30_DAYS
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def custom_dates(self) -> Self:
        if self.preset == Preset.CUSTOM_RANGE:
            if (
                not self.start_date
                or not self.end_date
                or self.start_date > self.end_date
            ):
                raise ValueError("Provide an ordered pair of calendar dates.")
            if self.start_date.year < 2 or self.end_date.year > 9998:
                raise ValueError(
                    "The dates must allow timezone conversion and a comparison period."
                )
        elif self.start_date or self.end_date:
            raise ValueError("Dates are available with CUSTOM_RANGE.")
        return self


class Interval(BaseModel):
    start: datetime | None
    end: datetime

    def contains(self, column):
        return (
            (column < self.end,)
            if self.start is None
            else (column >= self.start, column < self.end)
        )


Grain = Literal["hour", "day", "week", "month", "year", "century"]


class Period(BaseModel):
    preset: Preset
    current: Interval
    previous: Interval | None
    as_of: datetime
    timezone: Literal["Asia/Hebron"] = "Asia/Hebron"
    granularity: Grain

    def scan(self, column):
        start = self.previous.start if self.previous is not None else self.current.start
        return (
            (column < self.current.end,)
            if start is None
            else (column >= start, column < self.current.end)
        )


def _shift_months(value: datetime, count: int) -> datetime:
    year, month = divmod(value.year * 12 + value.month - 1 + count, 12)
    return value.replace(
        year=year,
        month=month + 1,
        day=min(value.day, monthrange(year, month + 1)[1]),
        fold=0,
    )


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, BUSINESS_ZONE)


def _window(start: datetime | None, end: datetime) -> Interval:
    return Interval(
        start=start.astimezone(timezone.utc) if start is not None else None,
        end=end.astimezone(timezone.utc),
    )


def _grain(days: int) -> Grain:
    if days <= 2:
        return "hour"
    if days <= 100:
        return "day"
    if days <= 700:
        return "week"
    if days <= 3300:
        return "month"
    return "year" if days <= 39000 else "century"


def resolve(filters: DateFilters, now: datetime) -> Period:
    local = now.astimezone(BUSINESS_ZONE)
    today = _midnight(local.date())
    month = today.replace(day=1)
    year = month.replace(month=1)
    preset = filters.preset
    if preset == Preset.ALL_TIME:
        return Period(
            preset=preset,
            current=_window(None, local),
            previous=None,
            as_of=now,
            granularity="month",
        )
    days = {
        Preset.TODAY: 1,
        Preset.YESTERDAY: 1,
        Preset.LAST_7_DAYS: 7,
        Preset.LAST_30_DAYS: 30,
        Preset.LAST_90_DAYS: 90,
    }.get(preset)
    months = {
        Preset.THIS_MONTH: 1,
        Preset.LAST_MONTH: 1,
        Preset.LAST_3_MONTHS: 3,
        Preset.LAST_6_MONTHS: 6,
        Preset.LAST_12_MONTHS: 12,
        Preset.THIS_YEAR: 12,
        Preset.LAST_YEAR: 12,
    }.get(preset)
    if days is not None:
        start = today - timedelta(days=days - 1 + int(preset == Preset.YESTERDAY))
        end = min(start + timedelta(days=days), local)
    elif months is not None:
        base = year if preset in (Preset.THIS_YEAR, Preset.LAST_YEAR) else month
        if preset in (Preset.LAST_MONTH, Preset.LAST_YEAR):
            offset = -months
        elif preset in (
            Preset.LAST_3_MONTHS,
            Preset.LAST_6_MONTHS,
            Preset.LAST_12_MONTHS,
        ):
            offset = 1 - months
        else:
            offset = 0
        start = _shift_months(base, offset)
        end = min(_shift_months(start, months), local)
    else:
        assert filters.start_date is not None and filters.end_date is not None
        start = _midnight(filters.start_date)
        days = (filters.end_date - filters.start_date).days + 1
        end = min(_midnight(filters.end_date + timedelta(days=1)), local)
    if start > end:
        raise HTTPException(422, "The reporting period cannot start in the future.")
    try:
        if days is not None:
            previous_start = start - timedelta(days=days)
            previous_end = end - timedelta(days=days)
        else:
            previous_start = _shift_months(start, -months)
            previous_end = _shift_months(end, -months)
    except (OverflowError, ValueError):
        raise HTTPException(
            422, "The comparison period is outside the supported calendar."
        ) from None
    return Period(
        preset=preset,
        current=_window(start, end),
        previous=_window(previous_start, previous_end),
        as_of=now,
        granularity=_grain((end.date() - start.date()).days + 1),
    )
