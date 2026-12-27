import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import HTTPException


class CustomerReportAdmission:
    def __init__(self) -> None:
        self._slot = asyncio.Semaphore(1)
        self._outstanding: Counter[UUID] = Counter()

    @asynccontextmanager
    async def reserve(self, merchant_id: UUID):
        # Bound the FIFO before acquiring a database connection. One tenant can use half its places.
        if self._outstanding[merchant_id] >= 4 or self._outstanding.total() >= 8:
            raise HTTPException(
                503,
                {
                    "code": "ANALYTICS_BUSY",
                    "message": "Customer reports are busy. Try again shortly.",
                },
                headers={"Retry-After": "1"},
            )
        self._outstanding[merchant_id] += 1
        try:
            async with self._slot:
                yield
        finally:
            self._outstanding[merchant_id] -= 1
            if not self._outstanding[merchant_id]:
                del self._outstanding[merchant_id]
