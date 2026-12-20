import asyncio
import secrets
import time
from collections import deque
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from fastapi import HTTPException, Request

COOKIE = "neuroguide_session"


def same_origin(request: Request):
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        if parsed.scheme != request.url.scheme or parsed.netloc != request.url.netloc:
            raise HTTPException(403, "Недопустимый источник запроса")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Недопустимый источник запроса")


def require_editor(request: Request):
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""
    settings = request.app.state.settings
    for role, configured in (("admin", settings.admin_token), ("editor", settings.editor_token)):
        expected = configured.get_secret_value()
        if expected and token and secrets.compare_digest(expected, token):
            return role
    raise HTTPException(401, "Нужен ключ доступа сотрудника", headers={"WWW-Authenticate": "Bearer"})


def require_admin(request: Request):
    if require_editor(request) != "admin":
        raise HTTPException(403, "Доступно администратору")
    return "admin"


class RateLimiter:
    """Bounded per-process limiter; run a single API worker."""
    def __init__(self, limit):
        self.limit, self.buckets = limit, {}

    def check(self, key):
        now = time.monotonic()
        if len(self.buckets) >= 10000 and key not in self.buckets:
            self.buckets = {k: v for k, v in self.buckets.items() if v and v[-1] > now - 60}
            if len(self.buckets) >= 10000:
                raise HTTPException(429, "Слишком много запросов", headers={"Retry-After": "60"})
        bucket = self.buckets.setdefault(key, deque())
        while bucket and bucket[0] <= now - 60:
            bucket.popleft()
        if len(bucket) >= self.limit:
            raise HTTPException(429, "Подождите минуту перед следующим запросом", headers={"Retry-After": "60"})
        bucket.append(now)


@asynccontextmanager
async def capacity(request):
    semaphore = request.app.state.capacity
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
    except TimeoutError:
        raise HTTPException(503, "Помощник занят. Повторите запрос позже.", headers={"Retry-After": "5"})
    try:
        yield
    finally:
        semaphore.release()
