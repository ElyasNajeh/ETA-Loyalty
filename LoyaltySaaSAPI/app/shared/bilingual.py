from typing import Literal

from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticCustomError
from sqlalchemy import CheckConstraint, or_

Language = Literal["ar", "en"]


def translation_constraint(table: str, field: str, limit: int) -> CheckConstraint:
    ar, en = f"{field}_ar", f"{field}_en"
    return CheckConstraint(
        f"({ar} IS NULL AND {en} IS NULL) OR "
        f"({ar} IS NOT NULL AND {en} IS NOT NULL "
        f"AND {ar} ~ '[^[:space:]]' AND {en} ~ '[^[:space:]]' "
        f"AND char_length({ar}) <= {limit} AND char_length({en}) <= {limit} "
        f"AND {field} IS NOT DISTINCT FROM {en})",
        name=f"ck_{table}_{field}_translations",
    )


def blank_as_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def _field_error(field: str) -> dict:
    return {
        "loc": (field,),
        "type": PydanticCustomError(
            "translation_required",
            "Supply both the Arabic and English versions.",
        ),
        "input": None,
    }


def validate_optional_pairs(data: BaseModel, fields: tuple[str, ...]) -> None:
    issues = []
    for field in fields:
        arabic, english = f"{field}_ar", f"{field}_en"
        ar, en = getattr(data, arabic), getattr(data, english)
        if (ar is None) != (en is None):
            issues.append(_field_error(arabic if ar is None else english))
    if issues:
        raise ValidationError.from_exception_data(type(data).__name__, issues)


def bilingual_values(
    changes: dict,
    *,
    required: tuple[str, ...] = (),
    optional: tuple[str, ...] = (),
    previous=None,
) -> dict:
    """Validate the merged text under the resource lock and keep the English compatibility field."""
    result = changes.copy()
    issues = []
    for field in (*required, *optional):
        arabic, english = f"{field}_ar", f"{field}_en"
        if previous is not None and arabic not in changes and english not in changes:
            continue
        ar = changes.get(arabic, getattr(previous, arabic, None))
        en = changes.get(english, getattr(previous, english, None))
        if (ar is None) != (en is None) or (field in required and ar is None):
            issues.extend(
                _field_error(key)
                for key, value in ((arabic, ar), (english, en))
                if value is None
            )
        elif (
            previous is not None
            and ar is en is None
            and getattr(previous, field) is not None
        ):
            # Clearing a legacy value must be explicit in both languages.
            issues.extend(
                _field_error(key) for key in (arabic, english) if key not in changes
            )
        result[field] = en
    if issues:
        errors = ValidationError.from_exception_data(
            "Bilingual content", issues
        ).errors(include_input=False)
        raise RequestValidationError(
            [{**error, "loc": ("body", *error["loc"])} for error in errors]
        )
    return result


def translated_search(model, term: str, *fields: str):
    # The compatibility column already covers both English and legacy text.
    return or_(
        *(
            getattr(model, field + suffix).icontains(term, autoescape=True)
            for field in fields
            for suffix in ("", "_ar")
        )
    )


def translated_sort(model, field: str, language: Language | None):
    return getattr(model, f"{field}_{language}" if language else field)
