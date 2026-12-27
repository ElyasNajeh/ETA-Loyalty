import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.features.analytics.admission import CustomerReportAdmission


@pytest.mark.asyncio
async def test_customer_report_queue_is_bounded_per_tenant_and_releases_cancellation():
    admission = CustomerReportAdmission()
    first_tenant, second_tenant = uuid4(), uuid4()
    arrived = []

    async def wait_for_slot(tenant, position):
        async with admission.reserve(tenant):
            arrived.append(position)

    async with admission.reserve(first_tenant):
        pending = [
            asyncio.create_task(wait_for_slot(first_tenant, position))
            for position in range(3)
        ]
        await asyncio.sleep(0)
        with pytest.raises(HTTPException) as busy:
            async with admission.reserve(first_tenant):
                pytest.fail("The tenant exceeded its queue limit.")
        assert busy.value.status_code == 503 and busy.value.headers == {
            "Retry-After": "1"
        }
        pending[1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending[1]
        other = asyncio.create_task(wait_for_slot(second_tenant, 3))
        await asyncio.sleep(0)
        assert not arrived
    await asyncio.gather(pending[0], pending[2], other)
    assert arrived == [0, 2, 3]
    async with admission.reserve(first_tenant):
        assert arrived == [0, 2, 3]
