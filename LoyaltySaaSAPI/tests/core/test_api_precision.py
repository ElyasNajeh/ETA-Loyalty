import json
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from app.features.analytics.schema import Change
from app.features.loyalty.schema import EarnInput, PreviewResponse
from app.features.rewards.schema import RewardPoints
from app.shared.fields import JSON_SAFE_INTEGER, MAX_BALANCE, ExactInteger


def test_point_balances_round_trip_without_browser_precision_loss():
    customer = {"id": uuid4(), "full_name": "Precision Fixture"}
    branch = uuid4()
    large = JSON_SAFE_INTEGER + 1
    preview = PreviewResponse(
        customer=customer,
        branch_id=branch,
        balance_before=large,
        calculated_points=1,
        balance_after=large + 1,
        purchase_amount=None,
        currency="USD",
        settings_version=1,
    )
    wire = json.loads(preview.model_dump_json())
    assert wire["balance_before"] == str(large) and wire["balance_after"] == str(
        large + 1
    )
    confirm = EarnInput(
        customer_id=customer["id"],
        branch_id=branch,
        settings_version=wire["settings_version"],
        expected_balance_before=wire["balance_before"],
        idempotency_key=uuid4(),
    )
    assert confirm.expected_balance_before == large
    assert json.loads(confirm.model_dump_json())["expected_balance_before"] == large
    assert (
        TypeAdapter(ExactInteger).dump_json(JSON_SAFE_INTEGER)
        == str(JSON_SAFE_INTEGER).encode()
    )
    assert json.loads(
        Change(
            current=large, previous=None, absolute=None, percentage=None
        ).model_dump_json()
    )["current"] == str(large)
    assert TypeAdapter(RewardPoints).validate_python(str(MAX_BALANCE)) == MAX_BALANCE


@pytest.mark.parametrize(
    "value", ["02", "1e3", "١٢", "9" * 20, "-1", str(MAX_BALANCE + 1), True, 1.5]
)
def test_reward_points_reject_noncanonical_or_out_of_range_values(value):
    with pytest.raises(ValidationError):
        TypeAdapter(RewardPoints).validate_python(value)
