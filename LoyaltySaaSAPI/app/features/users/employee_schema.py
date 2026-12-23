from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.features.authorization.registry import PERMISSION_CODE_PATTERN
from app.features.users.schema import Password, UserFilters, UserInput
from app.shared.fields import StrictInput


class EmployeeCreate(UserInput):
    password: Password
    branch_id: UUID


class EmployeeFilters(UserFilters):
    branch_id: UUID | None = None


class BranchAssignment(StrictInput):
    branch_id: UUID


PermissionCode = Annotated[str, StringConstraints(max_length=120, pattern=PERMISSION_CODE_PATTERN)]


class PermissionAssignment(StrictInput):
    permissions: Annotated[list[PermissionCode], Field(max_length=100)]

    @model_validator(mode="after")
    def unique_codes(self) -> Self:
        if len(set(self.permissions)) != len(self.permissions):
            raise ValueError("Permission codes must be unique.")
        return self


class AssignablePermission(StrictInput):
    code: str
    name: str
    description: str | None
