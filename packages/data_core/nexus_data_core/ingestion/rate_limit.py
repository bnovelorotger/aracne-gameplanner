import asyncio
import time
from collections import defaultdict, deque


class SlidingWindowRateLimiter:
    def __init__(self, requests_per_minute: int) -> None:
        self.limit = requests_per_minute
        self._events: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._events and now - self._events[0] >= 60:
                    self._events.popleft()
                if len(self._events) < self.limit:
                    self._events.append(now)
                    return
                wait_seconds = max(0.01, 60 - (now - self._events[0]))
            await asyncio.sleep(wait_seconds)


class GridRateLimits:
    def __init__(self, central_rpm: int, series_global_rpm: int, series_per_id_rpm: int) -> None:
        self.central = SlidingWindowRateLimiter(central_rpm)
        self.series_global = SlidingWindowRateLimiter(series_global_rpm)
        self.series_per_id_rpm = series_per_id_rpm
        self._series: defaultdict[str, SlidingWindowRateLimiter] = defaultdict(
            lambda: SlidingWindowRateLimiter(self.series_per_id_rpm)
        )

    async def acquire_central(self) -> None:
        await self.central.acquire()

    async def acquire_series(self, series_id: str) -> None:
        await asyncio.gather(
            self.series_global.acquire(),
            self._series[series_id].acquire(),
        )
