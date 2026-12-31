import asyncio
import logging
import signal
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from random import uniform
from uuid import UUID

import httpx
from redis.asyncio import Redis
from sqlalchemy import Interval, bindparam, delete, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import app.features.authorization.model  # noqa: F401 - registers Role and UserPermission
from app.core.config import settings
from app.core.logging import configure_logging, log_event
from app.core.redis import create_redis
from app.db.database import SessionLocal, engine, verify_runtime_role
from app.features.auth.model import AuthSession
from app.features.customers.model import Customer
from app.features.customers.proof import has_promotional_consent
from app.features.marketing.model import (
    CampaignRecipient,
    DeliveryProvider,
    RecipientStatus,
)
from app.features.marketing.reactivation import still_eligible as reactivation_eligible
from app.features.marketing.worker import run_campaigns
from app.features.subscriptions.transition import run_expirations
from app.features.wallet.google import (
    AMBIGUOUS_ERRORS,
    GoogleError,
    GoogleWallet,
    load_google_credentials,
)
from app.features.wallet.google_service import sync_resource
from app.features.wallet.health import HEARTBEAT_FILE, publish_heartbeat
from app.features.wallet.model import (
    GoogleClass,
    GoogleObject,
    JobStatus,
    WalletDevice,
    WalletJob,
    WalletPass,
    WalletRegistration,
)
from app.features.wallet.passkit import apns_ssl_context, load_credentials

_BATCH_SIZE = 8
_DEVICE_PAGE = 32
_MAX_ATTEMPTS = 5
_LEASE = timedelta(minutes=5)
_CLAIM_SQL = """
    WITH candidates AS (
        SELECT job.id, {tag} AS update_tag
        FROM wallet_update_jobs AS job
        {joins}
        WHERE job.status IN ('PENDING', 'PROCESSING') AND job.next_attempt_at <= statement_timestamp()
            AND {scope}
        ORDER BY job.next_attempt_at, job.id
        LIMIT :batch_size
        FOR UPDATE OF job SKIP LOCKED
    )
    UPDATE wallet_update_jobs AS job
    SET status = 'PROCESSING',
        attempts = CASE WHEN job.claimed_tag = candidates.update_tag THEN job.attempts + 1 ELSE 1 END,
        claimed_tag = candidates.update_tag,
        next_attempt_at = clock_timestamp() + :lease,
        updated_at = clock_timestamp()
    FROM candidates
    WHERE job.id = candidates.id
    RETURNING job.id, job.pass_id, job.claimed_tag, job.attempts, job.next_attempt_at AS lease_until,
        job.google_class_id, job.google_object_id
"""
_CLAIM = text(
    _CLAIM_SQL.format(
        tag="pass.update_tag",
        scope="job.pass_id IS NOT NULL",
        joins="JOIN apple_wallet_passes AS pass ON pass.id = job.pass_id AND pass.merchant_id = job.merchant_id",
    )
).bindparams(bindparam("lease", type_=Interval()))
_GOOGLE_CLAIM = text(
    _CLAIM_SQL.format(
        tag="coalesce(class.update_tag, object.update_tag)",
        scope="job.pass_id IS NULL",
        joins="""LEFT JOIN google_wallet_classes AS class ON class.id = job.google_class_id AND class.merchant_id = job.merchant_id
             LEFT JOIN google_wallet_objects AS object ON object.id = job.google_object_id AND object.merchant_id = job.merchant_id""",
    )
).bindparams(bindparam("lease", type_=Interval()))


@dataclass
class Claim:
    id: UUID
    pass_id: UUID | None
    claimed_tag: int
    attempts: int
    lease_until: datetime
    google_class_id: UUID | None = None
    google_object_id: UUID | None = None


@dataclass(frozen=True)
class Delivery:
    error: str | None = None
    retry_after: float | None = None
    invalid: bool = False
    invalid_since: datetime | None = None
    accepted: bool = False


def _retry_after(value: str | None) -> float:
    if not value:
        return 0.0
    if value.isascii() and value.isdigit():
        return float(min(int(value[:6]), 86_400))
    try:
        retry_at = parsedate_to_datetime(value)
        return min(
            max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds()), 86_400
        )
    except (ValueError, TypeError, OverflowError):
        return 0.0


def _apns_result(response: httpx.Response) -> Delivery:
    if response.status_code == 200:
        return Delivery(accepted=True)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    reason = payload.get("reason")
    if response.status_code == 410 and reason == "Unregistered":
        milliseconds = payload.get("timestamp")
        if type(milliseconds) is int:
            try:
                invalid_since = datetime.fromtimestamp(
                    milliseconds / 1000, timezone.utc
                )
            except (OverflowError, OSError, ValueError):
                pass
            else:
                return Delivery(invalid=True, invalid_since=invalid_since)
        return Delivery("APNS_INVALID_RESPONSE")
    if response.status_code == 400 and reason == "BadDeviceToken":
        return Delivery(invalid=True)
    if response.status_code == 429:
        return Delivery(
            "APNS_RATE_LIMITED", _retry_after(response.headers.get("Retry-After"))
        )
    if 500 <= response.status_code < 600:
        return Delivery(
            "APNS_SERVER_ERROR",
            max(900.0, _retry_after(response.headers.get("Retry-After"))),
        )
    if response.status_code == 403:
        return Delivery("APNS_CREDENTIAL_REJECTED")
    if reason == "IdleTimeout":
        return Delivery("APNS_IDLE_TIMEOUT", 0.0)
    return Delivery("APNS_REQUEST_REJECTED")


async def _send(
    client: httpx.AsyncClient, slots: asyncio.Semaphore, token: str
) -> Delivery:
    async with slots:
        try:
            async with asyncio.timeout(12):
                response = await client.post(f"/3/device/{token}", json={})
        except (httpx.TransportError, TimeoutError):
            return Delivery("APNS_TRANSPORT_ERROR", 0.0)
    return _apns_result(response)


def _claim_conditions(claim: Claim):
    return (
        WalletJob.id == claim.id,
        WalletJob.status == JobStatus.PROCESSING,
        WalletJob.claimed_tag == claim.claimed_tag,
        WalletJob.next_attempt_at == claim.lease_until,
    )


async def _claim_jobs(db: AsyncSession, *, google: bool = False) -> list[Claim]:
    rows = (
        await db.execute(
            _GOOGLE_CLAIM if google else _CLAIM,
            {"batch_size": _BATCH_SIZE, "lease": _LEASE},
        )
    ).mappings()
    return [Claim(**row) for row in rows]


async def _next_devices(claim: Claim, after: UUID | None) -> list:
    async with SessionLocal.begin() as db:
        expiry = await db.scalar(
            update(WalletJob)
            .where(
                *_claim_conditions(claim),
                WalletJob.next_attempt_at > func.clock_timestamp(),
            )
            .values(next_attempt_at=func.clock_timestamp() + _LEASE)
            .returning(WalletJob.next_attempt_at)
        )
        if expiry is None:
            return []
        claim.lease_until = expiry
        query = (
            select(WalletDevice.id, WalletDevice.push_token, WalletDevice.updated_at)
            .join(WalletRegistration, WalletRegistration.device_id == WalletDevice.id)
            .where(WalletRegistration.pass_id == claim.pass_id)
            .order_by(WalletDevice.id)
            .limit(_DEVICE_PAGE)
        )
        if after is not None:
            query = query.where(WalletDevice.id > after)
        return list((await db.execute(query)).all())


async def _deliver(
    client: httpx.AsyncClient, slots: asyncio.Semaphore, device
) -> Delivery:
    result = await _send(client, slots, device.push_token)
    if result.invalid:
        async with SessionLocal.begin() as db:
            condition = (
                WalletDevice.id == device.id,
                WalletDevice.push_token == device.push_token,
                WalletDevice.updated_at == device.updated_at,
            )
            if (
                result.invalid_since is None
                or device.updated_at <= result.invalid_since
            ):
                await db.execute(delete(WalletDevice).where(*condition))
    return result


async def _finish(
    db: AsyncSession,
    claim: Claim,
    result: Delivery,
    *,
    interrupted: bool = False,
    apple_accepted: bool = False,
) -> None:
    job = await db.scalar(
        select(WalletJob)
        .where(
            *_claim_conditions(claim),
            WalletJob.next_attempt_at > func.clock_timestamp(),
        )
        .with_for_update()
    )
    if job is None:
        return
    if claim.pass_id is not None:
        target, model = claim.pass_id, WalletPass
    elif claim.google_class_id is not None:
        target, model = claim.google_class_id, GoogleClass
    else:
        target, model = claim.google_object_id, GoogleObject
    current_tag = await db.scalar(select(model.update_tag).where(model.id == target))
    job.updated_at = func.clock_timestamp()
    if current_tag != claim.claimed_tag or interrupted:
        job.status = JobStatus.PENDING
        job.next_attempt_at = func.clock_timestamp()
        if claim.pass_id is not None or job.last_error not in AMBIGUOUS_ERRORS:
            job.last_error = result.error if result.error in AMBIGUOUS_ERRORS else None
        if current_tag != claim.claimed_tag:
            job.attempts = 0
            job.claimed_tag = None
        else:
            job.attempts = max(0, job.attempts - 1)
    elif result.error is None:
        if claim.pass_id is None and job.last_error in AMBIGUOUS_ERRORS:
            # Google PATCH has no documented revision precondition. Re-read after
            # an ambiguous response has had time to settle on the provider side.
            job.status = JobStatus.PENDING
            job.next_attempt_at = func.clock_timestamp() + timedelta(seconds=90)
            job.last_error = "GOOGLE_CONFIRMATION_PENDING"
        else:
            job.status = JobStatus.COMPLETED
            job.last_error = None
    else:
        job.last_error = result.error
        if result.retry_after is not None and claim.attempts < _MAX_ATTEMPTS:
            seconds = max(result.retry_after, 5 * 2 ** (claim.attempts - 1)) + uniform(
                0, 2.5
            )
            job.status = JobStatus.PENDING
            job.next_attempt_at = func.clock_timestamp() + timedelta(seconds=seconds)
        else:
            job.status = JobStatus.FAILED
            log_event(
                logging.WARNING,
                "wallet_update_failed",
                reason=result.error,
                attempts=claim.attempts,
            )
    if claim.pass_id is not None and job.status in (
        JobStatus.COMPLETED,
        JobStatus.FAILED,
    ):
        recipient = CampaignRecipient
        rows = await db.scalars(
            select(recipient)
            .where(
                recipient.merchant_id == job.merchant_id,
                recipient.customer_id
                == select(WalletPass.customer_id)
                .where(WalletPass.id == claim.pass_id)
                .scalar_subquery(),
                recipient.apple_status == RecipientStatus.PROCESSING,
                recipient.apple_pass_tag <= claim.claimed_tag,
            )
            .with_for_update()
        )
        for row in rows:
            consented = await db.scalar(
                select(has_promotional_consent(row.merchant_id, row.customer_id))
            )
            ineligible_reactivation = (
                row.reactivation_cycle is not None
                and not await db.scalar(
                    select(reactivation_eligible(provider=DeliveryProvider.APPLE))
                    .select_from(CampaignRecipient)
                    .join(
                        Customer,
                        (Customer.merchant_id == CampaignRecipient.merchant_id)
                        & (Customer.id == CampaignRecipient.customer_id),
                    )
                    .where(
                        CampaignRecipient.campaign_id == row.campaign_id,
                        CampaignRecipient.customer_id == row.customer_id,
                        CampaignRecipient.merchant_id == row.merchant_id,
                        Customer.is_active,
                    )
                )
            )
            if not consented:
                row.apple_status = RecipientStatus.SKIPPED
                row.apple_skip_reason = "MARKETING_AUTHORIZATION_REQUIRED"
            elif ineligible_reactivation:
                row.apple_status = RecipientStatus.SKIPPED
                row.apple_skip_reason = "REACTIVATION_INELIGIBLE"
            elif apple_accepted:
                row.apple_status = RecipientStatus.ACCEPTED
                row.apple_accepted_at = func.clock_timestamp()
            elif job.status == JobStatus.FAILED:
                row.apple_status = RecipientStatus.FAILED
                row.apple_skip_reason = result.error
            else:
                row.apple_status = RecipientStatus.SKIPPED
                row.apple_skip_reason = "APPLE_PASS_NOT_REGISTERED"
            log_event(
                logging.INFO,
                "apple_campaign_recipient_result",
                campaign_id=str(row.campaign_id),
                status=row.apple_status.value,
                reason=row.apple_skip_reason,
                attempt=claim.attempts,
            )


async def _process(
    claim: Claim,
    client: httpx.AsyncClient,
    slots: asyncio.Semaphore,
    stop: asyncio.Event,
) -> None:
    outcome = Delivery()
    accepted = False
    after = None
    if claim.attempts > _MAX_ATTEMPTS:
        outcome = Delivery("APNS_LEASE_RETRIES_EXHAUSTED")
    else:
        while not stop.is_set():
            devices = await _next_devices(claim, after)
            if not devices:
                break
            results = await asyncio.gather(
                *(_deliver(client, slots, device) for device in devices),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, Exception):
                    log_event(
                        logging.ERROR,
                        "wallet_delivery_processing_failed",
                        error=type(result).__name__,
                    )
                    result = Delivery("WALLET_DELIVERY_PROCESSING_ERROR", 0)
                accepted |= result.accepted
                if result.retry_after is not None and (
                    outcome.retry_after is None
                    or result.retry_after > outcome.retry_after
                ):
                    outcome = result
                elif result.error and outcome.error is None:
                    outcome = result
            if len(devices) < _DEVICE_PAGE:
                break
            after = devices[-1].id
    async with SessionLocal.begin() as db:
        await _finish(
            db, claim, outcome, interrupted=stop.is_set(), apple_accepted=accepted
        )


async def _cleanup(db: AsyncSession) -> None:
    for status, retention in (
        (JobStatus.COMPLETED, timedelta(days=1)),
        (JobStatus.FAILED, timedelta(days=14)),
    ):
        old_ids = (
            select(WalletJob.id)
            .where(
                WalletJob.status == status,
                WalletJob.updated_at < func.statement_timestamp() - retention,
            )
            .order_by(WalletJob.updated_at, WalletJob.id)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
        await db.execute(delete(WalletJob).where(WalletJob.id.in_(old_ids)))


async def _process_google(
    claim: Claim, client: GoogleWallet, redis: Redis, stop: asyncio.Event
) -> None:
    result = Delivery()
    if claim.attempts > _MAX_ATTEMPTS:
        result = Delivery("GOOGLE_LEASE_RETRIES_EXHAUSTED")
    elif not stop.is_set():
        async with SessionLocal() as db:
            try:
                if claim.google_class_id is not None:
                    await sync_resource(
                        db, client, redis, GoogleClass, claim.google_class_id
                    )
                elif claim.google_object_id is not None:
                    await sync_resource(
                        db, client, redis, GoogleObject, claim.google_object_id
                    )
            except GoogleError as exc:
                if exc.code == "GOOGLE_OBJECT_CLASS_UNAVAILABLE":
                    async with db.begin():
                        class_target = await db.scalar(
                            select(GoogleClass.id)
                            .join(
                                GoogleObject, GoogleObject.class_ref == GoogleClass.id
                            )
                            .where(GoogleObject.id == claim.google_object_id)
                        )
                    try:
                        program = await sync_resource(
                            db, client, redis, GoogleClass, class_target
                        )
                    except GoogleError as class_error:
                        result = Delivery(class_error.code, class_error.retry_after)
                    else:
                        result = (
                            Delivery("GOOGLE_OBJECT_CLASS_UNAVAILABLE", 30)
                            if program.review == "APPROVED"
                            else Delivery("GOOGLE_CLASS_REVIEW_REQUIRED")
                        )
                else:
                    result = Delivery(exc.code, exc.retry_after)
    async with SessionLocal.begin() as db:
        await _finish(db, claim, result, interrupted=stop.is_set())


async def run_worker(
    client: httpx.AsyncClient | GoogleWallet,
    stop: asyncio.Event,
    google_redis: Redis | None = None,
) -> None:
    slots = asyncio.Semaphore(_BATCH_SIZE)
    loop = asyncio.get_running_loop()
    cleanup_at = 0.0
    while not stop.is_set():
        try:
            async with SessionLocal.begin() as db:
                claims = await _claim_jobs(db, google=google_redis is not None)
            if loop.time() >= cleanup_at:
                cleanup_at = loop.time() + 300
                try:
                    async with SessionLocal.begin() as db:
                        await _cleanup(db)
                except SQLAlchemyError as exc:
                    # Retention failures must never roll back a valid claim or starve delivery.
                    log_event(
                        logging.WARNING,
                        "wallet_worker_cleanup_error",
                        error=type(exc).__name__,
                    )
            if claims:
                tasks = (
                    (
                        _process_google(claim, client, google_redis, stop)
                        for claim in claims
                    )
                    if google_redis is not None
                    else (_process(claim, client, slots, stop) for claim in claims)
                )
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, Exception):
                        log_event(
                            logging.ERROR,
                            "wallet_worker_job_error",
                            error=type(result).__name__,
                        )
                continue
        except (SQLAlchemyError, OSError) as exc:
            log_event(
                logging.WARNING,
                "wallet_worker_database_error",
                error=type(exc).__name__,
                sqlstate=getattr(getattr(exc, "orig", None), "sqlstate", None),
                provider="GOOGLE" if google_redis is not None else "APPLE",
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except TimeoutError:
            pass


async def main() -> None:
    configure_logging()
    # The standalone process does not import FastAPI routes that register this relationship.
    # Configure the complete imported model graph before advertising worker readiness.
    AuthSession.registry.configure()
    apple = settings.APPLE_WALLET_ENABLED and settings.APPLE_APNS_ENABLED
    google = settings.GOOGLE_WALLET_ENABLED
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signum, stop.set)
        except NotImplementedError:
            signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))

    # HTTPX request logs include the full URL, which contains the push token.
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        await verify_runtime_role()
        async with AsyncExitStack() as resources:
            async with asyncio.TaskGroup() as workers:
                wallet = None
                redis = await resources.enter_async_context(create_redis())
                if apple:
                    context = apns_ssl_context(load_credentials())
                    apns = await resources.enter_async_context(
                        httpx.AsyncClient(
                            base_url=settings.APPLE_APNS_HOST,
                            http1=False,
                            http2=True,
                            verify=context,
                            trust_env=False,
                            timeout=8,
                            headers={"apns-topic": settings.APPLE_PASS_TYPE_ID},
                        )
                    )
                    workers.create_task(run_worker(apns, stop))
                if google:
                    wallet = GoogleWallet(load_google_credentials())
                    resources.push_async_callback(wallet.aclose)
                    workers.create_task(run_worker(wallet, stop, redis))
                workers.create_task(
                    run_campaigns(stop, wallet, redis if google else None)
                )
                workers.create_task(run_expirations(stop))
                workers.create_task(publish_heartbeat(redis, stop))
                log_event(
                    logging.INFO, "wallet_worker_started", apple=apple, google=google
                )
    finally:
        HEARTBEAT_FILE.unlink(missing_ok=True)
        await engine.dispose()
        log_event(logging.INFO, "wallet_worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
