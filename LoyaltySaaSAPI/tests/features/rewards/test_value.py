from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.features.loyalty.model import ProgramType
from app.features.rewards.model import RewardType
from app.features.rewards.value import maximum_value, point_cost


def voucher(value):
    return SimpleNamespace(
        program_type=ProgramType.POINTS,
        reward_type=RewardType.VOUCHER,
        points_required=100,
        reward_value=Decimal(value),
    )


@pytest.mark.parametrize(
    ("balance", "amount"),
    [
        (10, 0),
        (24, 0),
        (25, 1),
        (49, 1),
        (50, 2),
        (99, 3),
        (100, 4),
        (163, 6),
        (250, 10),
        (500, 20),
        (1000, 40),
    ],
)
def test_whole_currency_examples(balance, amount):
    reward = voucher("4")
    assert maximum_value(reward, balance) == amount
    assert point_cost(reward, amount + 1) > balance
    assert amount == 0 or point_cost(reward, amount) <= balance


def test_rounding_up_does_not_overspend():
    reward = voucher("3")
    assert point_cost(reward, 1) == 34
    assert maximum_value(reward, 33) == 0
    assert maximum_value(reward, 34) == 1
    assert point_cost(reward, 2) == 67
    assert maximum_value(reward, 2**63 - 1) == ((2**63 - 1) * 3) // 100
