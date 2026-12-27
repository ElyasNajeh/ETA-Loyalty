from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.features.loyalty.calculation import calculate_points
from app.features.loyalty.model import EarningMode, LoyaltySettings, RoundingMode
from app.features.loyalty.schema import (
    MAX_BALANCE,
    MAX_RULE_POINTS,
    EarnInput,
    PreviewInput,
    SettingsPatch,
)


def rules(**changes):
    return LoyaltySettings(
        **{
            "earning_mode": EarningMode.PURCHASE_BASED,
            "purchase_amount_per_rule": Decimal("10"),
            "points_per_rule": 1,
            "rounding_mode": RoundingMode.FLOOR,
            "minimum_purchase_amount": Decimal(0),
            **changes,
        }
    )


@pytest.mark.parametrize(
    ("rounding", "amount", "points"),
    [
        (RoundingMode.FLOOR, "19.9999", 1),
        (RoundingMode.FLOOR, "20.0000", 2),
        (RoundingMode.ROUND, "14.9999", 1),
        (RoundingMode.ROUND, "15.0000", 2),
        (RoundingMode.CEIL, "10.0001", 2),
        (RoundingMode.CEIL, "10.0000", 1),
        (RoundingMode.CEIL, "0", 0),
    ],
)
def test_purchase_rounding(rounding, amount, points):
    assert (
        calculate_points(rules(rounding_mode=rounding), Decimal(amount), None) == points
    )


def test_fractional_rule_and_precision_near_rounding_tie():
    assert (
        calculate_points(
            rules(purchase_amount_per_rule=Decimal("0.3"), points_per_rule=3),
            Decimal("0.7"),
            None,
        )
        == 7
    )
    settings = rules(
        purchase_amount_per_rule=Decimal("99999999999999.9999"),
        rounding_mode=RoundingMode.ROUND,
    )
    assert calculate_points(settings, Decimal("49999999999999.9999"), None) == 0
    assert calculate_points(settings, Decimal("50000000000000.0000"), None) == 1


@pytest.mark.parametrize(
    ("mode", "manual_points", "fixed"),
    [
        (EarningMode.PURCHASE_BASED, None, 1),
        (EarningMode.VISIT_BASED, None, 4),
        (EarningMode.MANUAL, 8, 8),
    ],
)
def test_minimum_and_cap_in_every_mode(mode, manual_points, fixed):
    settings = rules(
        earning_mode=mode, points_per_rule=4, minimum_purchase_amount=Decimal(1)
    )
    with pytest.raises(HTTPException, match="Purchase amount is required"):
        calculate_points(settings, None, manual_points)
    assert calculate_points(settings, Decimal("0.9999"), manual_points) == 0
    assert calculate_points(settings, Decimal("2.5"), manual_points) == fixed
    settings.maximum_points_per_transaction = 1
    assert calculate_points(settings, Decimal("10000"), manual_points) == 1


def test_optional_amount_and_manual_input_rules():
    assert (
        calculate_points(
            rules(earning_mode=EarningMode.VISIT_BASED, points_per_rule=7), None, None
        )
        == 7
    )
    assert (
        calculate_points(rules(earning_mode=EarningMode.MANUAL), None, MAX_RULE_POINTS)
        == MAX_RULE_POINTS
    )
    with pytest.raises(HTTPException, match="Manual points are required"):
        calculate_points(rules(earning_mode=EarningMode.MANUAL), None, None)
    with pytest.raises(HTTPException, match="calculates points automatically"):
        calculate_points(rules(), Decimal(20), 5)


@pytest.mark.parametrize(
    "amount", ["NaN", "Infinity", "-0.01", "0.00001", "100000000000000", True]
)
def test_invalid_monetary_inputs(amount):
    with pytest.raises(ValidationError):
        PreviewInput(customer_id=uuid4(), purchase_amount=amount)


@pytest.mark.parametrize(
    "patch",
    [
        {"purchase_amount_per_rule": "0"},
        {"minimum_purchase_amount": "-1"},
        {"points_per_rule": 0},
        {"points_per_rule": MAX_RULE_POINTS + 1},
        {"maximum_points_per_transaction": -1},
        {"points_per_rule": "2"},
        {"currency": "ZZZ"},
        {"currency": "XXX"},
        {"currency": "XTS"},
        {"currency": "usd"},
        {"currency": None},
        {"version": 8},
    ],
)
def test_invalid_settings(patch):
    with pytest.raises(ValidationError):
        SettingsPatch.model_validate(patch)


def test_bounds_and_request_canonicalization():
    customer_id = uuid4()
    for code in ("ILS", "USD", "JPY", "CLF", "XCG", "XAD", "ZWG"):
        assert SettingsPatch(currency=code).currency == code
    assert PreviewInput(
        customer_id=customer_id, purchase_amount="99999999999999.9999"
    ).purchase_amount == Decimal(
        "99999999999999.9999",
    )
    assert (
        PreviewInput(customer_id=customer_id, purchase_amount="-0")
        .purchase_amount.as_tuple()
        .sign
        == 0
    )
    assert SettingsPatch(maximum_points_per_transaction=None).model_dump(
        exclude_unset=True
    ) == {
        "maximum_points_per_transaction": None,
    }
    base = {
        "customer_id": customer_id,
        "idempotency_key": uuid4(),
        "settings_version": 1,
    }
    assert (
        EarnInput(**base, expected_balance_before=MAX_BALANCE).expected_balance_before
        == MAX_BALANCE
    )
    with pytest.raises(ValidationError):
        EarnInput(**base, expected_balance_before=MAX_BALANCE + 1)
    with pytest.raises(ValidationError):
        PreviewInput(customer_id=customer_id, manual_points=True)
