from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.shared.bilingual import Language, blank_as_none, validate_optional_pairs
from app.shared.fields import (
    Name,
    Phone,
    StrictBool,
    StrictInput,
    multiline_text,
    no_control_characters,
)
from app.shared.pagination import ListFilters

DEFAULT_PROXIMITY_RADIUS = 100


Latitude = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False, strict=True)]
Longitude = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False, strict=True)]
Radius = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
Address = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    AfterValidator(multiline_text),
]
ProximityMessage = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    AfterValidator(no_control_characters),
]
OptionalMessage = Annotated[ProximityMessage | None, BeforeValidator(blank_as_none)]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ClockTime = Annotated[
    str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
]


LocationLabel = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
    AfterValidator(no_control_characters),
]


class ApproachLocation(StrictInput):
    latitude: Latitude
    longitude: Longitude
    label: LocationLabel | None = None


Approaches = Annotated[list[ApproachLocation], Field(max_length=9)]


def coordinate_precision(value: float | None) -> float | None:
    if value is not None and value != round(value, 7):
        raise ValueError("Use up to seven decimal places.")
    return value


def validate_locations(
    latitude: float | None,
    longitude: float | None,
    locations: list[dict],
    enabled: bool,
) -> None:
    if enabled and not locations:
        raise ValueError("Add a second location before enabling proximity.")
    if not locations:
        return
    if latitude is None or longitude is None:
        raise ValueError("Provide the primary location first.")
    seen = [(latitude, longitude)]
    for item in locations:
        lat, lng = item["latitude"], item["longitude"]
        coordinate_precision(lat)
        coordinate_precision(lng)
        if any(
            abs(lat - x) <= 0.000001000001
            and min(abs(lng - y), 360 - abs(lng - y)) <= 0.000001000001
            for x, y in seen
        ):
            raise ValueError("Locations must be distinct.")
        seen.append((lat, lng))


class OpeningInterval(StrictInput):
    opens: ClockTime
    closes: ClockTime

    @model_validator(mode="after")
    def distinct_times(self) -> Self:
        if self.opens == self.closes:
            raise ValueError("Opening and closing times must be different.")
        return self


WorkingHours = dict[Weekday, list[OpeningInterval]]


class BranchDetails(StrictInput):
    phone: Phone | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    proximity_enabled: StrictBool = False
    proximity_radius: Radius | None = DEFAULT_PROXIMITY_RADIUS
    working_hours: WorkingHours | None = None

    @model_validator(mode="after")
    def proximity_configuration(self) -> Self:
        if self.proximity_enabled and (self.latitude is None or self.longitude is None):
            raise ValueError("Enabled proximity requires latitude and longitude.")
        return self


class BranchCreate(BranchDetails):
    location_label: LocationLabel | None = None
    approach_locations: Approaches = Field(default_factory=list)
    name_ar: Name
    name_en: Name
    address_ar: Address
    address_en: Address
    proximity_message_ar: OptionalMessage = None
    proximity_message_en: OptionalMessage = None

    @model_validator(mode="after")
    def proximity_message_pair(self) -> Self:
        validate_optional_pairs(self, ("proximity_message",))
        coordinate_precision(self.latitude)
        coordinate_precision(self.longitude)
        validate_locations(
            self.latitude,
            self.longitude,
            [item.model_dump() for item in self.approach_locations],
            self.proximity_enabled,
        )
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Provide both latitude and longitude, or omit both.")
        return self


class BranchUpdate(StrictInput):
    location_label: LocationLabel | None = None
    approach_locations: Approaches = Field(default_factory=list)
    name_ar: Name | None = None
    name_en: Name | None = None
    address_ar: Address | None = None
    address_en: Address | None = None
    phone: Phone | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    proximity_enabled: StrictBool | None = None
    apple_proximity_enabled: StrictBool | None = None
    google_proximity_enabled: StrictBool | None = None
    proximity_radius: Radius | None = None
    proximity_message_ar: OptionalMessage = None
    proximity_message_en: OptionalMessage = None
    working_hours: WorkingHours | None = None

    @model_validator(mode="after")
    def required_fields(self) -> Self:
        coordinate_precision(self.latitude)
        coordinate_precision(self.longitude)
        flags = {
            "proximity_enabled",
            "apple_proximity_enabled",
            "google_proximity_enabled",
        }
        if not self.model_fields_set or any(
            getattr(self, flag) is None for flag in flags & self.model_fields_set
        ):
            raise ValueError(
                "Provide changes and keep required branch fields non-null."
            )
        if (
            "proximity_enabled" in self.model_fields_set
            and len(flags & self.model_fields_set) > 1
        ):
            raise ValueError("Use either the shared proximity flag or provider flags.")
        return self


class BranchResponse(BranchDetails):
    location_label: str | None = None
    approach_locations: Approaches = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    merchant_id: UUID
    name: str
    name_ar: str | None
    name_en: str | None
    address: str
    address_ar: str | None
    address_en: str | None
    proximity_message: str | None
    proximity_message_ar: str | None
    proximity_message_en: str | None
    apple_proximity_enabled: bool = False
    google_proximity_enabled: bool = False
    is_active: bool
    created_at: datetime
    updated_at: datetime


class BranchFilters(ListFilters):
    sort_by: Literal["name", "created_at"] = "created_at"
    sort_language: Language | None = None
