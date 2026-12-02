"""Token-bucket rate limits in Redis, shared by every API replica.

A bucket holds up to `capacity` tokens and refills at `per_second`. Each request takes one;
an empty bucket means 429 with Retry-After. The whole read-refill-take step runs as one Lua
script, so concurrent requests on different replicas can't both take the last token, and it
uses Redis's clock (TIME), so replicas with skewed clocks agree.

If Redis is down, requests are allowed (fail open) and a warning is logged: a cache outage
shouldn't take the restaurant's app down. Redis only ever holds data that can be lost.
"""

import hashlib
import logging
from dataclasses import dataclass

import redis.asyncio as redis
from redis.exceptions import RedisError

from app.api import Problem
from app.config import settings

log = logging.getLogger(__name__)
client = redis.from_url(settings.redis_url)

_BUCKET = client.register_script("""
local capacity, rate = tonumber(ARGV[1]), tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1e6
local b = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens, ts = tonumber(b[1]) or capacity, tonumber(b[2]) or now
tokens = math.min(capacity, tokens + (now - ts) * rate)
local allowed = tokens >= 1
if allowed then tokens = tokens - 1 end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(capacity / rate * 1000))
if allowed then return 0 end
return math.ceil((1 - tokens) / rate * 1000)
""")


@dataclass(frozen=True)
class Limit:
    name: str
    capacity: int  # burst size
    per_second: float  # sustained rate


# Generous per restaurant: stops a runaway client or loop, never a busy dinner rush.
TENANT = Limit("tenant", capacity=200, per_second=20)
# Password guessing. Per account and IP: 5 tries, then one a minute, so a guesser slows only
# themselves. Per account from anywhere: a loose ceiling (50, then one every 72 s, i.e. 50 an
# hour) against guessing from many IPs; places the account has signed in from before skip it,
# so nobody can keep the owner out of their own restaurant. Per IP: 20, then one every 6 s.
LOGIN_ACCOUNT_IP = Limit("login-account-ip", capacity=5, per_second=1 / 60)
LOGIN_ACCOUNT = Limit("login-account", capacity=50, per_second=1 / 72)
LOGIN_IP = Limit("login-ip", capacity=20, per_second=1 / 6)
KNOWN_IP_DAYS = 90
# New restaurants per IP: 20, then one every 72 minutes (20 a day). Stops one script from
# filling the database with tenants; a family-run restaurant signs up once.
SIGNUP_IP = Limit("signup-ip", capacity=20, per_second=20 / 86400)
# Reset emails per address: 3, then one every 10 minutes, so nobody can flood a mailbox.
RESET_ACCOUNT = Limit("reset-account", capacity=3, per_second=1 / 600)
# Receipt scans per person (each one is a Claude call): a stack of 30 at the end of the week,
# then one a minute. Stops one staff login (or a script with it) from draining the budget.
RECEIPT_USER = Limit("receipt-user", capacity=30, per_second=1 / 60)


def _known_key(account: str) -> str:
    return f"rl:known:{hashlib.sha256(account.encode()).hexdigest()}"


def _ip_tag(ip: str) -> str:
    return hashlib.sha256(ip.encode()).hexdigest()[:32]  # no raw IPs kept in Redis


async def remember_ip(account: str, ip: str) -> None:
    """This account signed in from this IP: it skips the account-wide ceiling from now on."""
    try:
        await client.sadd(_known_key(account), _ip_tag(ip))
        await client.expire(_known_key(account), KNOWN_IP_DAYS * 86400)
    except RedisError:
        log.warning("rate limiter unavailable; known IP not saved", exc_info=True)


async def check_password_guess(account: str, ip: str) -> None:
    """All three login buckets for one password attempt (login, sign-up, invite accept)."""
    await check(LOGIN_IP, ip)
    await check(LOGIN_ACCOUNT_IP, f"{account}|{ip}")
    try:
        known = bool(await client.sismember(_known_key(account), _ip_tag(ip)))
    except RedisError:
        known = True  # fail open, like check()
    if not known:
        await check(LOGIN_ACCOUNT, account)


async def check(limit: Limit, key: str) -> None:
    """Take one token from this key's bucket, or raise 429 with Retry-After."""
    try:
        wait_ms = int(
            await _BUCKET(keys=[f"rl:{limit.name}:{key}"], args=[limit.capacity, limit.per_second])
        )
    except RedisError:
        log.warning("rate limiter unavailable; allowing request (%s)", limit.name, exc_info=True)
        return
    if wait_ms:
        seconds = max(1, -(-wait_ms // 1000))  # round up: never tell a client to retry too early
        raise Problem(429, "Too many requests. Try again shortly.", {"Retry-After": str(seconds)})
