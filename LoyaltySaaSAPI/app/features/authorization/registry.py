from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping
from uuid import UUID


class RoleName(StrEnum):
    SUPER_ADMIN = "SUPER_ADMIN"
    MERCHANT_OWNER = "MERCHANT_OWNER"
    EMPLOYEE = "EMPLOYEE"


ROLE_IDS: Mapping[RoleName, UUID] = MappingProxyType(
    {
        RoleName.SUPER_ADMIN: UUID("c9c30743-83a7-45da-8091-4cb1f7a10701"),
        RoleName.MERCHANT_OWNER: UUID("c9c30743-83a7-45da-8091-4cb1f7a10702"),
        RoleName.EMPLOYEE: UUID("c9c30743-83a7-45da-8091-4cb1f7a10703"),
    }
)


@dataclass(frozen=True)
class PermissionDefinition:
    name: str
    description: str | None = None


PERMISSION_CODE_PATTERN = r"^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$"
BRANCH_READ = "branch.read"
CUSTOMERS_VIEW = "customers.view"
CUSTOMERS_CREATE = "customers.create"
CUSTOMERS_UPDATE = "customers.update"
CUSTOMERS_RECOVER = "customers.recover"
CUSTOMERS_CHANGE_STATUS = "customers.change_status"
LOYALTY_EARN = "loyalty.earn"
LOYALTY_REVERSE = "loyalty.reverse"
LOYALTY_TRANSACTIONS_VIEW = "loyalty.transactions.view"
REWARDS_VIEW = "rewards.view"
REWARDS_REDEEM = "rewards.redeem"
PERMISSIONS: Mapping[str, PermissionDefinition] = MappingProxyType(
    {
        BRANCH_READ: PermissionDefinition(
            "View assigned branch", "Read the branch to which the employee is assigned."
        ),
        CUSTOMERS_VIEW: PermissionDefinition(
            "View customers", "List, search and view merchant customers."
        ),
        CUSTOMERS_CREATE: PermissionDefinition(
            "Create customers", "Register customers at a merchant branch."
        ),
        CUSTOMERS_UPDATE: PermissionDefinition(
            "Update customers", "Update a customer's name or phone."
        ),
        CUSTOMERS_RECOVER: PermissionDefinition(
            "Recover customers", "Issue a link after verifying customer identity."
        ),
        CUSTOMERS_CHANGE_STATUS: PermissionDefinition(
            "Change customer status", "Activate or deactivate customers."
        ),
        LOYALTY_EARN: PermissionDefinition(
            "Earn loyalty points", "Preview and record customer point earnings."
        ),
        LOYALTY_REVERSE: PermissionDefinition(
            "Reverse loyalty earnings", "Reverse an eligible earning transaction."
        ),
        LOYALTY_TRANSACTIONS_VIEW: PermissionDefinition(
            "View loyalty transactions", "Read branch loyalty history."
        ),
        REWARDS_VIEW: PermissionDefinition(
            "View rewards", "Read the merchant reward catalog."
        ),
        REWARDS_REDEEM: PermissionDefinition(
            "Redeem rewards", "Preview and confirm point redemptions."
        ),
    }
)
