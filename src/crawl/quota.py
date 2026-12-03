"""Rate limits shared by every worker through Valkey.

One atomic script per decision, using the server clock, so workers on
different machines agree. A refused acquire takes nothing.
"""

ACQUIRE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local blocked = tonumber(redis.call('GET', KEYS[2]) or '0')
if blocked > now then return blocked - now end
local cap, period, gap = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts', 'next')
local tokens, ts, nxt = tonumber(s[1]) or cap, tonumber(s[2]) or now, tonumber(s[3]) or 0
tokens = math.min(cap, tokens + (now - ts) * cap / period)
if nxt > now then return nxt - now end
if tokens < 1 then return math.ceil((1 - tokens) * period / cap) end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens - 1), 'ts', now, 'next', now + gap)
redis.call('PEXPIRE', KEYS[1], math.ceil(math.max(period, gap) * 2))
return 0
"""
BLOCK = """
local t = redis.call('TIME')
local untilms = t[1] * 1000 + math.floor(t[2] / 1000) + tonumber(ARGV[1])
if untilms > tonumber(redis.call('GET', KEYS[1]) or '0') then
  redis.call('SET', KEYS[1], untilms, 'PX', ARGV[1])
end
return untilms
"""


class SharedQuota:
    def __init__(self, client, prefix: str = "crawl:quota:") -> None:
        self.prefix = prefix
        self._acquire = client.register_script(ACQUIRE)
        self._block = client.register_script(BLOCK)

    def acquire(
        self, key: str, *, capacity: int, period: float, min_interval: float = 0.0
    ) -> float:
        """Take one permit: 0.0 when granted, otherwise the seconds to wait."""
        keys = [f"{self.prefix}{key}", f"{self.prefix}{key}:blocked"]
        args = [capacity, int(period * 1000), int(min_interval * 1000)]
        return int(self._acquire(keys=keys, args=args)) / 1000

    def block(self, key: str, seconds: float) -> None:
        """Honor a server's Retry-After or exhausted limit for all workers."""
        self._block(keys=[f"{self.prefix}{key}:blocked"], args=[max(1, int(seconds * 1000))])
