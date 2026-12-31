import re

import phonenumbers

from app.shared.fields import normalize_phone_characters

_FORMATTED_PHONE = re.compile(r"\+?[0-9][0-9 ().-]*")


def normalize_phone(value: str) -> str:
    value = normalize_phone_characters(value).strip()
    error = "Enter a valid phone number with its country calling code (such as +970 or +972)."
    if not _FORMATTED_PHONE.fullmatch(value):
        raise ValueError(error)
    dialed = re.sub(r"[^+0-9]", "", value)
    if dialed.startswith("00"):
        dialed = "+" + dialed[2:]
    international = dialed.startswith("+")
    try:
        parsed = phonenumbers.parse(
            dialed, None if international else "PS", keep_raw_input=True
        )
    except phonenumbers.NumberParseException:
        raise ValueError(error) from None
    canonical = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    if not phonenumbers.is_valid_number(parsed) or not 3 <= len(canonical) <= 16:
        raise ValueError(error)
    if (international and canonical != dialed) or (
        not international
        and parsed.country_code_source
        != phonenumbers.CountryCodeSource.FROM_DEFAULT_COUNTRY
    ):
        raise ValueError(error)
    return canonical
