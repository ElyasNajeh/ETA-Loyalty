import re
from typing import Literal, Self

from pydantic import BaseModel, model_validator

from app.shared.fields import StrictInput

FIELD_LIMITS = {
    "merchant_name": 200,
    "merchant_type": 120,
    "merchant_description": 4000,
    "branch_name": 200,
    "branch_address": 2000,
}
PRIVATE_TEXT = re.compile(
    r"@|https?://|www\.|(?:\+?\d[ ().-]*){6,}|\b(?:password|secret|api[ _-]?key|token)\s*[:=]",
    re.I,
)


class TranslationRequest(StrictInput):
    field: Literal[
        "merchant_name",
        "merchant_type",
        "merchant_description",
        "branch_name",
        "branch_address",
    ]
    source: Literal["ar", "en"]
    text: str
    public_content: Literal[True]

    @model_validator(mode="after")
    def public_segment(self) -> Self:
        self.text = self.text.strip()
        if (
            not any(c.isalpha() for c in self.text)
            or len(self.text.encode()) > 500
            or len(self.text) > FIELD_LIMITS[self.field]
            or any(ord(c) < 32 or ord(c) == 127 for c in self.text)
            or PRIVATE_TEXT.search(self.text)
        ):
            raise ValueError(
                "Use a single short segment of public business text without contact or account details."
            )
        return self


class TranslationAvailability(BaseModel):
    enabled: bool


class TranslationResult(BaseModel):
    text: str
