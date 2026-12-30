import pytest

from app.features.loyalty.model import ProgramType
from app.features.wallet.activity import activity


@pytest.mark.parametrize(
    ("unit", "quantity", "en", "ar"),
    [
        ("POINTS", 1, "1 point", "نقطة واحدة"),
        ("POINTS", 2, "2 points", "نقطتين"),
        ("STAMPS", 1, "1 stamp", "ختم واحد"),
        ("STAMPS", 2, "2 stamps", "ختمين"),
        ("POINTS", 7, "7 points", "7 نقاط"),
        ("STAMPS", 22, "22 stamps", "22 ختم"),
    ],
)
def test_activity_uses_committed_units_locale_and_snapshot(unit, quantity, en, ar):
    program = ProgramType(unit)
    row = dict(kind="EARN", unit=unit, delta=quantity, balance=quantity, language=None)
    event = activity(row, program, quantity)
    assert f"You earned {en}!" in event.text("en")
    assert f"تمت إضافة {ar} إلى رصيدك" in event.text("ar")
    assert not activity(row, program, quantity + 1)
    assert not activity({**row, "kind": "REVERSAL"}, program, quantity)
    assert not activity({**row, "delta": 0}, program, quantity)
    row.update(
        kind="REDEEM",
        delta=-quantity,
        balance=0,
        language="ar",
        reward="Coffee",
        reward_ar="قهوة 50%",
        reward_en="Coffee",
    )
    event = activity(row, program, 0)
    assert event.text("en") == event.text("ar")
    assert "قهوة 50%" in event.text("en") and "0 " in event.text("en")
    message = event.change_message({"ar": "متجر %s", "en": "Store"}, "en")
    assert message.startswith(event.arabic.replace("%", "%%"))
    assert "%%s" in message and "50%%" in message and message.count("%@") == 1
