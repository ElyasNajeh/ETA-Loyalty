from typing import Annotated

import httpx
from fastapi import Depends, Request


def get_provider_http(request: Request) -> httpx.AsyncClient:
    return request.app.state.provider_http


ProviderHTTP = Annotated[httpx.AsyncClient, Depends(get_provider_http)]
