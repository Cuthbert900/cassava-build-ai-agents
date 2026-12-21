"""Push human review and appeal outcomes to the platform (backlog item 4).

Runs after the HTTP response is sent, so moderators never wait on the platform.
Failures are retried and logged, never silently dropped.
"""
import asyncio
import hashlib
import hmac
import json
import logging
from typing import Optional

import httpx

from .config import settings

log = logging.getLogger("moderator.webhook")
ATTEMPTS = 3


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def notify(event: str, payload: dict, url: Optional[str] = None, secret: Optional[str] = None,
                 transport: Optional[httpx.AsyncBaseTransport] = None, backoff_s: float = 0.5) -> bool:
    url = url or settings.webhook_url
    secret = secret or settings.webhook_secret
    if not url:
        return False
    body = json.dumps({"event": event, **payload}, sort_keys=True).encode()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Cassava-Signature"] = sign(body, secret)
    async with httpx.AsyncClient(timeout=5.0, transport=transport) as client:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                r = await client.post(url, content=body, headers=headers)
                if r.status_code < 300:
                    return True
                log.warning("webhook %s got HTTP %s (attempt %d/%d)", event, r.status_code, attempt, ATTEMPTS)
            except httpx.HTTPError as e:
                log.warning("webhook %s failed: %s (attempt %d/%d)", event, e, attempt, ATTEMPTS)
            if attempt < ATTEMPTS:
                await asyncio.sleep(backoff_s * 2 ** (attempt - 1))
    log.error("webhook %s gave up after %d attempts: %s", event, ATTEMPTS, payload)
    return False
