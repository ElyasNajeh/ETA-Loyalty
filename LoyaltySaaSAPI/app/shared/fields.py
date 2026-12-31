from decimal import Decimal
from typing import Annotated
from unicodedata import decimal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
)


def no_control_characters(value: str) -> str:
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError("Control characters are not allowed.")
    return value


def multiline_text(value: str) -> str:
    if any(
        (ord(character) < 32 and character not in "\r\n\t") or ord(character) == 127
        for character in value
    ):
        raise ValueError("Invalid control character in text.")
    return value


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(no_control_characters),
]
Search = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=255),
    AfterValidator(no_control_characters),
]
StrictBool = Annotated[bool, Field(strict=True)]
MAX_BALANCE = 2**63 - 1
JSON_SAFE_INTEGER = 2**53 - 1
IntegerString = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,18})$")]


def exact_integer(value: int) -> int | str:
    return value if abs(value) <= JSON_SAFE_INTEGER else str(value)


def parse_integer_string(value: object) -> object:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 19
        and value.isascii()
        and value.isdecimal()
        and (value == "0" or not value.startswith("0"))
    ):
        return int(value)
    return value


ExactInteger = Annotated[
    int, PlainSerializer(exact_integer, return_type=int | str, when_used="json")
]


def scale_amount(amount: Decimal) -> Decimal:
    return (amount or Decimal(0)).quantize(Decimal("0.0001"))


Money = Annotated[
    Decimal,
    Field(ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False),
    AfterValidator(scale_amount),
]
PositiveMoney = Annotated[
    Decimal,
    Field(gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False),
    AfterValidator(scale_amount),
]


def normalize_phone_characters(value: str) -> str:
    return "".join(
        str(decimal(character))
        if character.isdecimal()
        else " "
        if character in "\u00a0\u202f"
        else character
        for character in value
    )


def _phone_input(value: object) -> object:
    return normalize_phone_characters(value) if isinstance(value, str) else value


def phone_digits(value: str) -> str:
    if not any(character.isdigit() for character in value):
        raise ValueError("Phone number must contain digits.")
    return value


Phone = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=40, pattern=r"^\+?[0-9 ().-]+$"
    ),
    AfterValidator(phone_digits),
    BeforeValidator(_phone_input),
]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
