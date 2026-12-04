"""Retry limits and deterministic backoff/jitter computation."""

import math
import random
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.05
    factor: float = 2.0
    jitter: float = 0.1

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_attempts, bool)
            or not isinstance(self.max_attempts, int)
            or self.max_attempts < 1
        ):
            raise ValueError("max_attempts must be a positive integer")
        for name in ("base_delay", "factor", "jitter"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        if self.factor < 1:
            raise ValueError("factor must be at least 1")

    def delay(self, attempt_no: int, rng: random.Random) -> float:
        """Return the backoff delay before a retry after ``attempt_no``."""
        base = self.base_delay * (self.factor ** max(0, attempt_no - 1))
        return base + rng.uniform(0.0, self.jitter * base)
