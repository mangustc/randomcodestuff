import asyncio
from collections import deque


class DynamicLimiter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.in_flight = 0
        self.cond = asyncio.Condition()

    async def __aenter__(self) -> "DynamicLimiter":
        async with self.cond:
            while self.in_flight >= self.limit:
                await self.cond.wait()
            self.in_flight += 1
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        async with self.cond:
            self.in_flight -= 1
            self.cond.notify_all()

    async def set_limit(self, new_limit: int) -> None:
        async with self.cond:
            self.limit = new_limit
            self.cond.notify_all()


class AdaptiveManager:
    def __init__(
        self,
        window_size: int = 20,
        min_concurrency: int = 1,
        max_concurrency: int = 6,
        error_threshold: float = 0.30,
        slow_ms_threshold: float = 2000.0,
        adjust_every: int = 3,
    ) -> None:
        self.window_size = window_size
        self.min_concurrency = min_concurrency
        self.max_concurrency = max_concurrency
        self.error_threshold = error_threshold
        self.slow_ms_threshold = slow_ms_threshold
        self.adjust_every = adjust_every
        self._states: dict[str, dict] = {}

    def _get_state(self, api_key: str, initial_concurrency: int) -> dict:
        if api_key not in self._states:
            conc = max(self.min_concurrency, min(self.max_concurrency, initial_concurrency))
            self._states[api_key] = {
                "history": deque(maxlen=self.window_size),
                "concurrency": conc,
                "limiter": DynamicLimiter(conc),
                "since_adjust": 0,
            }
        return self._states[api_key]

    def get_limiter(self, api_key: str, initial_concurrency: int = 3) -> DynamicLimiter:
        return self._get_state(api_key, initial_concurrency)["limiter"]

    async def record(
        self,
        api_key: str,
        success: bool,
        elapsed_ms: float,
        initial_concurrency: int = 3,
    ) -> None:
        state = self._get_state(api_key, initial_concurrency)
        history: deque = state["history"]
        history.append((success, elapsed_ms))
        state["since_adjust"] += 1

        if len(history) >= 3 and state["since_adjust"] >= self.adjust_every:
            state["since_adjust"] = 0
            success_rate = sum(1 for ok, _ in history if ok) / len(history)
            error_rate = 1.0 - success_rate
            avg_ms = sum(ms for _, ms in history) / len(history)

            conc = state["concurrency"]
            if error_rate > self.error_threshold or avg_ms > self.slow_ms_threshold:
                conc = max(self.min_concurrency, conc - 1)
            elif error_rate <= 0.10 and avg_ms <= self.slow_ms_threshold / 2:
                conc = min(self.max_concurrency, conc + 1)

            if conc != state["concurrency"]:
                state["concurrency"] = conc
                await state["limiter"].set_limit(conc)

    def get_stats(self, api_keys: list[str] | None = None) -> dict:
        keys = api_keys if api_keys is not None else list(self._states.keys())
        stats = {}
        for key in keys:
            state = self._states.get(key)
            if not state:
                continue
            history = state["history"]
            if history:
                sr = sum(1 for ok, _ in history if ok) / len(history)
                avg = sum(ms for _, ms in history) / len(history)
            else:
                sr, avg = 1.0, 0.0
            stats[key] = {
                "success_rate": round(sr, 2),
                "avg_ms": round(avg, 1),
                "adjusted_concurrency": state["concurrency"],
            }
        return stats

    def reset(self) -> None:
        self._states.clear()
