import pytest

from app.features.customers.phone import normalize_phone


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("0599 123 456", "+970599123456"),
        ("+970-599-123-456", "+970599123456"),
        ("00970 599 123 456", "+970599123456"),
        ("٠٥٩٩ ١٢٣ ٤٥٦", "+970599123456"),
        ("+972 59 912 3456", "+972599123456"),
        ("+1 (202) 555-0143", "+12025550143"),
        ("+44 20 8366 1177", "+442083661177"),
    ],
)
def test_phone_normalization_preserves_explicit_country_codes(raw, canonical):
    assert normalize_phone(raw) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "123456",
        "0599-123-456 ext 12",
        "0599 123 ABC",
        "+9700599123456",
        "970599123456",
        "+99912345678",
        "+120255501430000",
        "   ",
        "00970\n599123456",
    ],
)
def test_invalid_or_ambiguous_phone_rejected(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)
