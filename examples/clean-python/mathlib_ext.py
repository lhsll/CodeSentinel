"""Well-structured helpers used as a clean baseline example."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Point:
    """Immutable 2D point."""

    x: float
    y: float

    def distance_to(self, other: Point) -> float:
        """Euclidean distance between two points."""
        dx = self.x - other.x
        dy = self.y - other.y
        return (dx * dx + dy * dy) ** 0.5


def clamp(value: float, low: float, high: float) -> float:
    """Clamp ``value`` into the inclusive range [low, high]."""
    if low > high:
        raise ValueError("low must not exceed high")
    return max(low, min(high, value))


def mean(values: list[float]) -> float:
    """Return the arithmetic mean; raises ValueError for an empty input."""
    if not values:
        raise ValueError("values must not be empty")
    return sum(values) / len(values)


def chunk(items: list[int], size: int) -> list[list[int]]:
    """Split ``items`` into consecutive chunks of at most ``size`` elements."""
    if size <= 0:
        raise ValueError("size must be positive")
    return [items[i : i + size] for i in range(0, len(items), size)]
