"""Python part of the multi-language example."""

from dataclasses import dataclass


@dataclass
class Product:
    sku: str
    price: float
    quantity: int = 0


def total_value(products: list[Product]) -> float:
    return sum(p.price * p.quantity for p in products)
