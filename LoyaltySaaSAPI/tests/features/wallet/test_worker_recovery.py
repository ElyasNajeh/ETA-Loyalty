import asyncio
import sys

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.features.wallet import worker

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_standalone_worker_import_registers_orm_relationships():
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import app.features.wallet.worker; from sqlalchemy.orm import configure_mappers; configure_mappers()",
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await asyncio.wait_for(process.communicate(), timeout=15)
    assert process.returncode == 0, stderr.decode()


async def test_worker_recovers_from_claim_database_failure(factory, monkeypatch):
    stop = asyncio.Event()
    claim = worker._claim_jobs
    attempts = 0

    async def transient_failure(db, *, google=False):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OperationalError(
                "synthetic statement", {}, RuntimeError("synthetic connection error")
            )
        result = await claim(db, google=google)
        stop.set()
        return result

    def unexpected_provider_request(request):
        pytest.fail(
            f"The empty queue attempted a provider request at {request.url.host}."
        )

    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "_claim_jobs", transient_failure)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(unexpected_provider_request)
    ) as client:
        async with asyncio.timeout(8):
            await worker.run_worker(client, stop)
    assert attempts == 2
    assert factory.kw["bind"].pool.checkedout() == 0
