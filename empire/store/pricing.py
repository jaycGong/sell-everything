"""Dynamic pricing engine — Multi-Armed Bandit (Thompson Sampling).

Each product has a set of price "arms". The engine explores prices,
records conversions, and converges on the revenue-maximizing price.

For MVP we use a simple Beta-distribution Thompson Sampling over
conversion rate, multiplied by price to estimate revenue per arm.
"""
from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass, field

log = logging.getLogger("empire.store.pricing")

# Default price arms (in fen / cents)
DEFAULT_ARMS = [2900, 3900, 4900, 6900]  # ¥29, ¥39, ¥49, ¥69


@dataclass
class PriceArm:
    price: int
    impressions: int = 0
    conversions: int = 0

    @property
    def alpha(self) -> float:
        return self.conversions + 1

    @property
    def beta(self) -> float:
        return max(self.impressions - self.conversions, 0) + 1

    @property
    def revenue_estimate(self) -> float:
        """Expected revenue per impression = E[conv_rate] * price."""
        rate = self.alpha / (self.alpha + self.beta)
        return rate * self.price


class PricingEngine:
    """Per-product MAB pricing. In-memory for MVP; persists via DB on events."""

    def __init__(self) -> None:
        # product_id -> list[PriceArm]
        self._arms: dict[int, list[PriceArm]] = {}
        # product_id -> override_price (int, fen) — 手动覆盖价格
        self._overrides: dict[int, int] = {}

    def init_product(self, product_id: int, base_price: int, arms: list[int] | None = None) -> None:
        price_list = arms or self._generate_arms(base_price)
        self._arms[product_id] = [PriceArm(price=p) for p in price_list]
        log.info("Pricing: initialized product %d with arms %s", product_id, price_list)

    def _generate_arms(self, base: int) -> list[int]:
        """Generate 3-4 price arms around the base price."""
        return sorted({max(base - 1000, 1900), base, base + 1000, base + 2000})

    def get_arms(self, product_id: int) -> list[int]:
        """获取所有价格档位（用于前端价格校验）"""
        if product_id not in self._arms:
            return []
        return [a.price for a in self._arms[product_id]]

    def set_override(self, product_id: int, price: int) -> None:
        """设置手动覆盖价格（绕过MAB，直接返回指定价格）"""
        self._overrides[product_id] = int(price)
        log.info("Pricing: set override price for product %d -> %d fen", product_id, price)

    def clear_override(self, product_id: int) -> None:
        """清除手动覆盖价格，恢复MAB动态定价"""
        if product_id in self._overrides:
            del self._overrides[product_id]
            log.info("Pricing: cleared override price for product %d", product_id)

    def get_override(self, product_id: int) -> int | None:
        """获取当前覆盖价格（无覆盖返回None）"""
        return self._overrides.get(product_id)

    def select_price(self, product_id: int, epsilon: float = 0.1) -> int:
        """Thompson Sampling: pick the arm with highest sampled revenue.

        如果设置了手动覆盖价格，直接返回覆盖价格（绕过MAB）。
        """
        # 优先返回覆盖价格
        override = self._overrides.get(product_id)
        if override is not None:
            return override

        if product_id not in self._arms:
            return settings_default()

        arms = self._arms[product_id]

        # Epsilon-greedy exploration
        if random.random() < epsilon:
            return random.choice(arms).price

        # Thompson Sampling: sample from each arm's Beta distribution
        best_revenue = -1.0
        best_price = arms[0].price
        for arm in arms:
            sampled_rate = random.betavariate(arm.alpha, arm.beta)
            revenue = sampled_rate * arm.price
            if revenue > best_revenue:
                best_revenue = revenue
                best_price = arm.price
        return best_price

    def record_impression(self, product_id: int, price: int) -> None:
        if product_id not in self._arms:
            return
        for arm in self._arms[product_id]:
            if arm.price == price:
                arm.impressions += 1
                return

    def record_conversion(self, product_id: int, price: int) -> None:
        if product_id not in self._arms:
            return
        for arm in self._arms[product_id]:
            if arm.price == price:
                arm.conversions += 1
                return

    def get_stats(self, product_id: int) -> list[dict]:
        if product_id not in self._arms:
            return []
        return [
            {
                "price": a.price,
                "impressions": a.impressions,
                "conversions": a.conversions,
                "conversion_rate": round(a.conversions / max(a.impressions, 1), 3),
                "revenue_estimate": round(a.revenue_estimate, 2),
            }
            for a in self._arms[product_id]
        ]


def settings_default() -> int:
    from config.settings import settings
    return settings.store_default_price * 100


# Singleton
pricing_engine = PricingEngine()
