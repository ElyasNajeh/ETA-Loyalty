import re
from unicodedata import decimal

import phonenumbers

_FORMATTED_PHONE = re.compile(r"\+?[0-9][0-9 ().-]*")


def normalize_phone(value: str) -> str:
    value = "".join(str(decimal(ch)) if ch.isdecimal() else ch for ch in value.strip())
    error = "Enter a valid Palestinian number or an international number with its country calling code."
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
