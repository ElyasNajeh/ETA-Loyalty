import asyncio
import logging
import signal
from datetime import timedelta
from secrets import token_hex, token_urlsafe

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import Interval, bindparam, event, func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.config import settings
from app.features.customers.model import Customer
from app.features.marketing import worker as marketing_worker
from app.features.merchants.model import Merchant
from app.features.subscriptions import transition
from app.features.wallet import service, worker
from app.features.wallet.model import (
    JobStatus,
    WalletDevice,
    WalletJob,
    WalletPass,
    WalletRegistration,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest_asyncio.fixture
async def passed_customer(factory, make_tenant, wallet_signer, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", factory)

    async def create(*, device_ids=(), shop=None, phone="+12025550143"):
        merchant, branches = shop or await make_tenant()
        customer = Customer(
            full_name="Test Member",
            phone=phone,
            registration_branch_id=branches[0].id,
            merchant_id=merchant.id,
        )
        async with factory.begin() as db:
            db.add(customer)
            await db.flush()
            serial = token_hex(16)
            wallet_pass = WalletPass(
                merchant_id=merchant.id,
                customer_id=customer.id,
                serial_number=serial,
                authentication_token=wallet_signer.credentials.encrypt_token(
                    serial, token_urlsafe(32)
                ),
            )
            db.add(wallet_pass)
            await db.flush()
            db.add_all(
                [
                    WalletRegistration(device_id=device_id, pass_id=wallet_pass.id)
                    for device_id in device_ids
                ]
            )
        return customer, wallet_pass

    return create


async def add_device(factory, token=None):
    async with factory.begin() as db:
        device = WalletDevice(
            device_library_identifier=token_hex(16), push_token=token or token_hex(32)
        )
        db.add(device)
    return device


async def rename(factory, customer_id, name):
    async with factory.begin() as db:
        await db.execute(
            update(Customer).where(Customer.id == customer_id).values(full_name=name)
        )


async def claims(factory):
    async with factory.begin() as db:
        return await worker._claim_jobs(db)


async def job_rows(factory):
    async with factory() as db:
        return list(await db.scalars(select(WalletJob).order_by(WalletJob.created_at)))


@pytest.mark.parametrize(
    ("status", "payload", "retry_after", "reason", "delay"),
    [
        (
            429,
            {"reason": "TooManyRequests"},
            "Fri, 01 Jan 2100 00:00:00 GMT",
            "APNS_RATE_LIMITED",
            86_400,
        ),
        (429, {"reason": "TooManyRequests"}, "invalid", "APNS_RATE_LIMITED", 0),
        (503, ["invalid provider body"], None, "APNS_SERVER_ERROR", 900),
        (403, None, None, "APNS_CREDENTIAL_REJECTED", None),
        (
            410,
            {"reason": "Unregistered", "timestamp": 10**30},
            None,
            "APNS_INVALID_RESPONSE",
            None,
        ),
        (
            410,
            {"reason": "Unregistered", "timestamp": True},
            None,
            "APNS_INVALID_RESPONSE",
            None,
        ),
        (400, {"reason": "IdleTimeout"}, None, "APNS_IDLE_TIMEOUT", 0),
        (400, {"reason": "UnknownReason"}, None, "APNS_REQUEST_REJECTED", None),
    ],
)
async def test_apns_response_preserves_registration_and_retry_classification(
    status, payload, retry_after, reason, delay
):
    headers = {"Retry-After": retry_after} if retry_after else {}
    response = httpx.Response(status, json=payload, headers=headers)
    assert worker._apns_result(response) == worker.Delivery(reason, delay)


async def test_arabic_branding_refresh_survives_worker_poll_failure(
    passed_customer, factory, monkeypatch
):
    device = await add_device(factory)
    customer, wallet_pass = await passed_customer(device_ids=[device.id])
    async with factory.begin() as db:
        merchant = await db.get(Merchant, customer.merchant_id)
        merchant.name_ar = "متجر"
        merchant.name_en = merchant.name
    stop = asyncio.Event()
    claim_jobs, process = worker._claim_jobs, worker._process
    polls, sent = [], []

    async def claim_after_failure(db, **options):
        polls.append(True)
        if len(polls) == 1:
            raise OSError("Synthetic database poll failure")
        return await claim_jobs(db, **options)

    async def finish_then_stop(*args):
        await process(*args)
        stop.set()

    async def local_apns(request):
        assert request.method == "POST" and request.content == b"{}"
        assert request.url.path == f"/3/device/{device.push_token}"
        sent.append(request.url.path)
        return httpx.Response(200)

    monkeypatch.setattr(worker, "_claim_jobs", claim_after_failure)
    monkeypatch.setattr(worker, "_process", finish_then_stop)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(local_apns), base_url="https://apns.example.test"
    ) as provider:
        await asyncio.wait_for(worker.run_worker(provider, stop), timeout=6)
    [job] = await job_rows(factory)
    assert len(polls) == 2 and len(sent) == 1
    assert job.pass_id == wallet_pass.id and job.status == JobStatus.COMPLETED


async def test_due_pass_is_delivered_when_job_retention_fails(
    passed_customer, factory, monkeypatch
):
    device = await add_device(factory)
    customer, wallet_pass = await passed_customer(device_ids=[device.id])
    await rename(factory, customer.id, "Changed Name")
    stop = asyncio.Event()
    process = worker._process

    async def fail_cleanup(db):
        raise OperationalError(
            "synthetic statement", {}, RuntimeError("retention unavailable")
        )

    async def finish_then_stop(*args):
        await process(*args)
        stop.set()

    async def local_apns(request):
        assert request.content == b"{}"
        return httpx.Response(200)

    monkeypatch.setattr(worker, "_cleanup", fail_cleanup)
    monkeypatch.setattr(worker, "_process", finish_then_stop)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(local_apns), base_url="https://apns.example.test"
    ) as provider:
        await asyncio.wait_for(worker.run_worker(provider, stop), timeout=6)
    [job] = await job_rows(factory)
    assert job.pass_id == wallet_pass.id and job.status == JobStatus.COMPLETED
    assert job.attempts == 1


async def test_worker_polls_local_jobs_and_shuts_down_with_providers_disabled(
    factory, monkeypatch
):
    for flag in ("APPLE_WALLET_ENABLED", "APPLE_APNS_ENABLED", "GOOGLE_WALLET_ENABLED"):
        monkeypatch.setattr(settings, flag, False)
    monkeypatch.setattr(marketing_worker, "SessionLocal", factory)
    monkeypatch.setattr(transition, "SessionLocal", factory)
    monkeypatch.setattr(worker, "engine", factory.kw["bind"])
    monkeypatch.setattr(worker, "configure_logging", lambda: None)
    callbacks = {}
    monkeypatch.setattr(
        asyncio.get_running_loop(), "add_signal_handler", callbacks.__setitem__
    )

    def provider_opened():
        pytest.fail("Disabled providers must never initialize.")

    monkeypatch.setattr(worker, "load_credentials", provider_opened)
    monkeypatch.setattr(worker, "load_google_credentials", provider_opened)
    due_polled, expiration_polled = asyncio.Event(), asyncio.Event()
    start_due, process_expirations = (
        marketing_worker.start_due,
        transition.process_expirations,
    )

    async def poll_due(db):
        result = await start_due(db)
        due_polled.set()
        return result

    async def poll_expirations(db):
        result = await process_expirations(db)
        expiration_polled.set()
        return result

    monkeypatch.setattr(marketing_worker, "start_due", poll_due)
    monkeypatch.setattr(transition, "process_expirations", poll_expirations)
    levels = {name: logging.getLogger(name).level for name in ("httpx", "httpcore")}
    task = asyncio.create_task(worker.main())
    try:
        await asyncio.wait_for(
            asyncio.gather(due_polled.wait(), expiration_polled.wait()), timeout=5
        )
        assert callbacks.keys() == {signal.SIGTERM, signal.SIGINT}
        callbacks[signal.SIGTERM]()
        await asyncio.wait_for(task, timeout=5)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for name, level in levels.items():
            logging.getLogger(name).setLevel(level)


async def test_updates_follow_commit_order_and_rollback_across_merchants(
    passed_customer, factory
):
    device = await add_device(factory)
    first, first_pass = await passed_customer(device_ids=[device.id])
    second, second_pass = await passed_customer(device_ids=[device.id])
    since = max(first_pass.update_tag, second_pass.update_tag)

    entered = asyncio.Event()

    async def competing_update():
        async with factory.begin() as db:
            entered.set()
            await db.execute(
                update(Customer)
                .where(Customer.id == second.id)
                .values(full_name="Committed Second")
            )

    async with factory() as db:
        transaction = await db.begin()
        try:
            await db.execute(
                update(Customer)
                .where(Customer.id == first.id)
                .values(full_name="Rolled Back")
            )
            waiting = asyncio.create_task(competing_update())
            await asyncio.wait_for(entered.wait(), 5)
            await asyncio.sleep(0.08)
            assert not waiting.done()
            async with factory() as reader:
                assert (
                    await service.updated_passes(
                        reader, device.device_library_identifier, since
                    )
                    is None
                )
        finally:
            await transaction.rollback()
    await asyncio.wait_for(waiting, 5)
    async with factory() as reader:
        serials, cursor = await service.updated_passes(
            reader, device.device_library_identifier, since
        )
    assert serials == [second_pass.serial_number]
    await rename(factory, first.id, "Committed First")
    async with factory() as reader:
        assert (
            await service.updated_passes(
                reader, device.device_library_identifier, cursor
            )
        )[0] == [first_pass.serial_number]
    assert len(await job_rows(factory)) == 2

    with pytest.raises(IntegrityError):
        async with factory.begin() as db:
            db.add(
                WalletPass(
                    merchant_id=second.merchant_id,
                    customer_id=first.id,
                    serial_number=token_hex(16),
                    authentication_token="synthetic",
                )
            )
    with pytest.raises(IntegrityError):
        async with factory.begin() as db:
            db.add(WalletJob(merchant_id=first.merchant_id, pass_id=second_pass.id))


async def test_worker_processes_all_devices_and_reclaims_abandoned_jobs(
    passed_customer, factory
):
    one, two = await add_device(factory), await add_device(factory)
    customer, wallet_pass = await passed_customer(device_ids=[one.id, two.id])
    no_device, _ = await passed_customer(phone="+12025550144")
    await rename(factory, customer.id, "New Name")
    await rename(factory, no_device.id, "No Device")
    first, second = await asyncio.gather(claims(factory), claims(factory))
    all_claimed = first + second
    assert len(all_claimed) == 2 and len({claim.id for claim in all_claimed}) == 2
    original = next(claim for claim in all_claimed if claim.pass_id == wallet_pass.id)
    async with factory.begin() as db:
        await db.execute(
            update(WalletJob)
            .where(WalletJob.id == original.id)
            .values(
                next_attempt_at=func.now() - timedelta(seconds=1),
            )
        )
    (reclaimed,) = await claims(factory)
    assert reclaimed.id == original.id and reclaimed.attempts == 2
    async with factory.begin() as db:
        await worker._finish(db, original, worker.Delivery())
    assert (await job_rows(factory))[0].status == JobStatus.PROCESSING

    delivered = set()

    async def send(request):
        assert request.content == b"{}"
        assert request.url.host == "api.push.apple.com"
        delivered.add(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200)

    stop = asyncio.Event()
    async with httpx.AsyncClient(
        base_url="https://api.push.apple.com", transport=httpx.MockTransport(send)
    ) as client:
        await worker._process(reclaimed, client, asyncio.Semaphore(2), stop)
        await worker._process(
            next(claim for claim in all_claimed if claim.pass_id != wallet_pass.id),
            client,
            asyncio.Semaphore(2),
            stop,
        )
    assert delivered == {one.push_token, two.push_token}
    assert {job.status for job in await job_rows(factory)} == {JobStatus.COMPLETED}
    async with factory.begin() as db:
        await db.execute(
            update(WalletJob).values(updated_at=func.now() - timedelta(days=2))
        )
        await worker._cleanup(db)
    assert not await job_rows(factory)


async def test_worker_coalesces_changes_and_retries_partial_delivery(
    passed_customer, factory
):
    first, second = await add_device(factory), await add_device(factory)
    customer, _ = await passed_customer(device_ids=[first.id, second.id])
    await rename(factory, customer.id, "First Update")
    (initial,) = await claims(factory)
    pushed = []

    async def send(request):
        token = request.url.path.rsplit("/", 1)[1]
        pushed.append(token)
        if len(pushed) == 1:
            await rename(factory, customer.id, "More Recent Update")
        if token == second.push_token:
            return httpx.Response(
                429, json={"reason": "TooManyRequests"}, headers={"Retry-After": "45"}
            )
        return httpx.Response(200)

    async with httpx.AsyncClient(
        base_url="https://api.push.apple.com", transport=httpx.MockTransport(send)
    ) as client:
        await worker._process(initial, client, asyncio.Semaphore(1), asyncio.Event())
        (pending,) = await job_rows(factory)
        assert pending.status == JobStatus.PENDING and pending.attempts == 0
        for attempt in range(1, worker._MAX_ATTEMPTS + 1):
            (claimed,) = await claims(factory)
            assert claimed.attempts == attempt
            await worker._process(
                claimed, client, asyncio.Semaphore(2), asyncio.Event()
            )
            (current,) = await job_rows(factory)
            assert current.last_error == "APNS_RATE_LIMITED"
            if attempt < worker._MAX_ATTEMPTS:
                assert current.status == JobStatus.PENDING
                assert current.next_attempt_at - current.updated_at >= timedelta(
                    seconds=44
                )
                async with factory.begin() as db:
                    await db.execute(
                        update(WalletJob).values(
                            next_attempt_at=func.now() - timedelta(seconds=1)
                        )
                    )
        assert current.status == JobStatus.FAILED
    assert len(pushed) == (worker._MAX_ATTEMPTS + 1) * 2
    await rename(factory, customer.id, "Update After Failure")
    assert [job.status for job in await job_rows(factory)] == [
        JobStatus.FAILED,
        JobStatus.PENDING,
    ]


async def test_invalid_delivery_does_not_retire_a_refreshed_token(
    passed_customer, factory, wallet_signer
):
    stale, invalid = await add_device(factory), await add_device(factory)
    customer, wallet_pass = await passed_customer(device_ids=[stale.id, invalid.id])
    await rename(factory, customer.id, "Schedule")
    (claim,) = await claims(factory)

    async def send(request):
        if request.url.path.endswith(stale.push_token):
            token = wallet_signer.credentials.decrypt_token(
                wallet_pass.serial_number, wallet_pass.authentication_token
            )
            async with factory() as db:
                await service.register_device(
                    db,
                    wallet_signer.credentials,
                    wallet_pass.serial_number,
                    f"ApplePass {token}",
                    stale.device_library_identifier,
                    "7f" * 32,
                )
        return httpx.Response(400, json={"reason": "BadDeviceToken"})

    async with httpx.AsyncClient(
        base_url="https://api.push.apple.com", transport=httpx.MockTransport(send)
    ) as client:
        await worker._process(claim, client, asyncio.Semaphore(2), asyncio.Event())
    async with factory() as db:
        (remaining,) = list(await db.scalars(select(WalletDevice)))
        assert remaining.id == stale.id and remaining.push_token == "7f" * 32
        assert len(list(await db.scalars(select(WalletRegistration)))) == 1
        assert await db.get(WalletPass, wallet_pass.id) is not None


async def test_merchant_wide_change_coalesces_jobs_for_only_its_passes(
    passed_customer, factory, make_tenant
):
    shop = await make_tenant()
    first, first_pass = await passed_customer(shop=shop)
    _, second_pass = await passed_customer(shop=shop, phone="+12025550144")
    _, outside_pass = await passed_customer()
    async with factory.begin() as db:
        await db.execute(
            update(Merchant)
            .where(Merchant.id == first.merchant_id)
            .values(description="New description")
        )
    jobs = await job_rows(factory)
    assert {job.pass_id for job in jobs} == {first_pass.id, second_pass.id}
    async with factory() as db:
        tags = dict(
            (await db.execute(select(WalletPass.id, WalletPass.update_tag))).all()
        )
    assert (
        tags[first_pass.id]
        == tags[second_pass.id]
        > tags[outside_pass.id]
        == outside_pass.update_tag
    )
    async with factory.begin() as db:
        await db.execute(
            update(Merchant)
            .where(Merchant.id == first.merchant_id)
            .values(description="Another description")
        )
    assert {job.id for job in await job_rows(factory)} == {job.id for job in jobs}


async def test_update_query_plans_and_merchant_wide_database_round_trips(
    factory, make_tenant
):
    from time import perf_counter

    merchant, branches = await make_tenant("Performance Fixture")
    async with factory.begin() as db:
        await db.execute(
            text("""
            INSERT INTO customers (id, merchant_id, registration_branch_id, full_name, phone)
            SELECT gen_random_uuid(), :merchant, :branch, 'Performance Customer', '+1202555' || lpad(n::text, 4, '0')
            FROM generate_series(1, 1200) AS n
        """),
            {"merchant": merchant.id, "branch": branches[0].id},
        )
        await db.execute(
            text("""
            INSERT INTO apple_wallet_passes (id, merchant_id, customer_id, serial_number, authentication_token)
            SELECT gen_random_uuid(), merchant_id, id, replace(id::text, '-', ''), 'synthetic'
            FROM customers WHERE merchant_id = :merchant
        """),
            {"merchant": merchant.id},
        )

    statements = []
    engine = factory.kw["bind"].sync_engine

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    started = perf_counter()
    try:
        async with factory.begin() as db:
            await db.execute(
                update(Merchant)
                .where(Merchant.id == merchant.id)
                .values(description="Update all 1200 passes")
            )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    elapsed_ms = (perf_counter() - started) * 1000
    assert len(statements) == 1
    print(
        f"Wallet merchant-wide scheduling: 1200 passes, {len(statements)} client statement, {elapsed_ms:.2f} ms"
    )

    statements.clear()
    event.listen(engine, "before_cursor_execute", capture)
    started = perf_counter()
    try:
        async with factory.begin() as db:
            await db.execute(
                text("""
                UPDATE branches SET latitude = 31.77, longitude = 35.21, proximity_enabled = true
                WHERE merchant_id = :merchant AND id = :branch
            """),
                {"merchant": merchant.id, "branch": branches[0].id},
            )
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    elapsed_ms = (perf_counter() - started) * 1000
    assert len(statements) == 1
    print(
        f"Wallet proximity branch update: 1200 passes, {len(statements)} client statement, {elapsed_ms:.2f} ms"
    )

    async with factory.begin() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(WalletJob)
                .where(WalletJob.merchant_id == merchant.id)
            )
            == 1200
        )
        await db.execute(
            text("""
            UPDATE wallet_update_jobs SET status = 'COMPLETED'
            WHERE id NOT IN (SELECT id FROM wallet_update_jobs ORDER BY id LIMIT 8)
        """)
        )
        await db.execute(text("ANALYZE apple_wallet_passes"))
    async with factory.kw["bind"].connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("VACUUM (ANALYZE) wallet_update_jobs"))
    async with factory.begin() as db:
        plan = (
            (
                await db.execute(
                    text(
                        "EXPLAIN (ANALYZE, TIMING OFF, COSTS OFF) " + worker._CLAIM.text
                    ).bindparams(bindparam("lease", type_=Interval())),
                    {"batch_size": 8, "lease": worker._LEASE},
                )
            )
            .scalars()
            .all()
        )
        assert (
            await db.scalar(text("SELECT to_regclass('ix_wallet_jobs_due')"))
            is not None
        )
        print("Wallet due-job execution plan\n" + "\n".join(plan))
