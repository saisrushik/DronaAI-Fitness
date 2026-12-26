"""Circuit breaker: stops calling a provider that keeps failing, then tries it again later."""

import time
from collections.abc import Callable


class CircuitBreaker:
    """Closed: calls go through. Open: calls are skipped until the cool-down ends.

    After the cool-down one trial call is allowed. If it succeeds the circuit closes; if it
    fails the circuit opens again.
    """

    def __init__(
        self,
        failure_threshold: int,
        cooldown_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._failures = 0
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._open_until

    def record_success(self) -> None:
        self._failures = 0
        self._open_until = 0.0

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self._threshold:
            self.open_for(self._cooldown)

    def open_for(self, seconds: float | None = None) -> None:
        """Opens the circuit now, for a rate limit or an unusable provider."""
        self._failures = max(self._failures, self._threshold)
        self._open_until = self._clock() + (seconds if seconds else self._cooldown)
