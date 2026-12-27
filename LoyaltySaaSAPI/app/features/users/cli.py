import argparse
import asyncio
import sys
import warnings
from getpass import GetPassWarning, getpass

from asyncpg import PostgresError
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.db.database import SessionLocal, engine
from app.core.logging import configure_logging
from app.features.authorization.model import Role, UserPermission
from app.features.authorization.registry import RoleName
from app.features.users.schema import PasswordReplacement, UserInput, Username
from app.features.users.service import create_account, reset_super_admin_password

# Ensure standalone ORM use registers the authorization relationship targets.
assert Role.metadata is UserPermission.metadata


def _read_password() -> PasswordReplacement:
    # getpass can otherwise fall back to echoed input when a terminal cannot disable echo.
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return PasswordReplacement(
            new_password=getpass("New password: "),
            password_confirmation=getpass("Confirm password: "),
        )


async def _run(
    action: str, username: str, profile: UserInput | None, password: str
) -> None:
    configure_logging()
    try:
        async with SessionLocal() as db:
            if action == "create" and profile is not None:
                await create_account(db, profile, password, RoleName.SUPER_ADMIN)
            else:
                await reset_super_admin_password(db, username, password)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage Super Admin credentials on a trusted terminal."
    )
    parser.add_argument("command", choices=("create", "reset-password"))
    args = parser.parse_args(argv)
    if not sys.stdin.isatty():
        print("An interactive terminal is required.", file=sys.stderr)
        return 1
    try:
        username = TypeAdapter(Username).validate_python(input("Username: "))
        profile = None
        if args.command == "create":
            profile = UserInput(
                username=username,
                full_name=input("Full name: "),
                email=input("Email: "),
            )
        password = _read_password().new_password.get_secret_value()
        asyncio.run(_run(args.command, username, profile, password))
    except ValidationError:
        print(
            "Invalid account fields, password length, or password confirmation.",
            file=sys.stderr,
        )
        return 1
    except HTTPException as exc:
        print(exc.detail, file=sys.stderr)
        return 1
    except (GetPassWarning, EOFError, KeyboardInterrupt):
        print(
            "Command cancelled or secure terminal input unavailable.", file=sys.stderr
        )
        return 1
    except (SQLAlchemyError, PostgresError, OSError):
        print(
            "The database operation failed. Check connectivity and migration status.",
            file=sys.stderr,
        )
        return 1
    print(
        "Super Admin created."
        if args.command == "create"
        else "Password reset and all sessions revoked."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
