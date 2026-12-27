from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.features.authorization.registry import ROLE_IDS, RoleName
from app.features.users import cli
from app.features.users.model import User
from app.features.users.schema import UserInput


def test_requires_interactive_terminal(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main(["create"]) == 1
    assert "interactive terminal" in capsys.readouterr().err


@pytest.mark.parametrize("matches", [True, False])
def test_cli_password_confirmation_and_prompt_only(monkeypatch, capsys, matches):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    inputs = iter(["Platform", "Platform Operator", "platform@example.com"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    password = "fixture secret only"
    passwords = iter([password, password if matches else "other fixture secret"])
    monkeypatch.setattr(cli, "getpass", lambda _: next(passwords))
    execute = AsyncMock()
    monkeypatch.setattr(cli, "_run", execute)
    assert cli.main(["create"]) == (0 if matches else 1)
    assert execute.await_count == int(matches)
    if matches:
        assert execute.call_args.args[1] == "platform"
        assert execute.call_args.args[3] == password
    output = capsys.readouterr()
    assert password not in output.out + output.err


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cli_creates_only_super_admin_and_reset_revokes_sessions(
    browser, factory, make_user, login, monkeypatch
):
    monkeypatch.setattr(cli, "SessionLocal", factory)
    password = "initial test password"
    data = UserInput(
        username="platform", full_name="Platform Operator", email="platform@example.com"
    )
    await cli._run("create", data.username, data, password)
    async with factory() as db:
        user = await db.scalar(select(User).where(User.username == "platform"))
        assert user.role_id == ROLE_IDS[RoleName.SUPER_ADMIN]
    with pytest.raises(HTTPException) as duplicate:
        await cli._run("create", data.username, data, password)
    assert duplicate.value.status_code == 409
    await make_user("owner", role=RoleName.MERCHANT_OWNER)
    with pytest.raises(HTTPException) as forbidden_target:
        await cli._run("reset-password", "owner", None, "replacement test password")
    assert forbidden_target.value.status_code == 404
    async with browser() as client, browser() as new:
        assert (await login(client, "platform")).status_code == 200
        await cli._run("reset-password", "platform", None, "replacement test password")
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        assert (await client.post("/api/v1/auth/refresh")).status_code == 401
        assert (
            await login(new, "platform", "replacement test password")
        ).status_code == 200
