"""Private fixed-destination transport for the governed gateway."""

import os
import stat
from pathlib import Path

import httpx2
from django.conf import settings

from apps.core.controls import Denied
from apps.finance.mandates import COUNT, INFERENCE

SECRET_PATH = Path("/run/secrets/raos_openai_key")


def protected_key():
    fd = os.open(SECRET_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid not in {0, os.geteuid()}
        ):
            raise Denied("unsafe_secret")
        key = f.read(1025).strip()
        if not 1 <= len(key) <= 1024 or any(c < 33 or c > 126 for c in key):
            raise Denied("unsafe_secret")
        return key.decode("ascii")


async def fixed_post(endpoint, wire, key, request_id, timeout):
    if endpoint not in (COUNT, INFERENCE):
        raise Denied("endpoint_denied")
    async with httpx2.AsyncClient(
        trust_env=False,
        follow_redirects=False,
        timeout=timeout,
        transport=httpx2.AsyncHTTPTransport(
            retries=0,
            trust_env=False,
            proxy="http://egress:3128" if settings.RAOS_PILOT else None,
        ),
    ) as client:
        return await client.post(
            endpoint,
            json=wire,
            headers={
                "Authorization": "Bearer " + key,
                "X-Client-Request-Id": str(request_id),
            },
        )
