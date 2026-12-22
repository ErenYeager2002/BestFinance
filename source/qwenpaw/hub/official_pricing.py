"""Exact official reference prices; unsupported billing conditions stay unpriced."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time

import httpx

logger = logging.getLogger(__name__)
STEP_URL = "https://platform.stepfun.com/docs/zh/guides/pricing/details.md"


def parse_step_prices(text: str) -> dict:
    # Only the token-based text table, never audio/search or future/account tiers.
    if "人民币" not in text or "单位：元／百万 tokens" not in text:
        return {}
    section = text.split("## 文本与多模态模型", 1)
    if len(section) != 2:
        return {}
    section = section[1].split("\n## ", 1)[0]
    if "| Model ID | 输入价格（缓存未命中） | 输入价格（缓存命中） | 输出价格 |" not in section:
        return {}
    notes = " ".join(re.findall(r"<Note.*?</Note>", section, re.S))
    prices = {}
    for model, uncached, cached, output in re.findall(
        r"^\|\s*`(step-[a-z0-9.-]+)`\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*$", section, re.M,
    ):
        # Step 5 has a future/account-specific transition in the official notice.
        if model in notes or model.startswith("step-5"):
            continue
        try:
            values = [Decimal(x) for x in (uncached, cached, output)]
        except InvalidOperation:
            continue
        if all(x.is_finite() and x >= 0 for x in values) and values[1] <= values[0]:
            prices[model] = dict(zip(("input", "cache_read", "output"), map(str, values)))
    return prices


def calculate_cost(record: dict, price: dict) -> Decimal | None:
    prompt = record.get("prompt_tokens", 0)
    cached = record.get("cache_read_tokens", 0)
    output = record.get("completion_tokens", 0)
    calls = record.get("call_count", 0)
    # Normalised OpenAI-style input includes cache hits. Missing observation is
    # not evidence of zero cache; unsupported writes/denominators stay blank.
    if (calls <= 0 or record.get("cache_observed_calls") != calls
            or record.get("cache_eligible_input_tokens") != prompt
            or record.get("cache_write_tokens", 0) != 0
            or min(prompt, cached, output) < 0 or cached > prompt):
        return None
    return ((prompt - cached) * Decimal(price["input"])
            + cached * Decimal(price["cache_read"])
            + output * Decimal(price["output"])) / Decimal(1000000)


class OfficialPricing:
    def __init__(self, cache_dir: Path, *, transport=None):
        self.cache_dir = cache_dir
        self.transport = transport
        self.lock = asyncio.Lock()
        self.next_check = 0.0
        self.snapshot = None

    async def _step_snapshot(self):
        async with self.lock:
            if time.time() < self.next_check:
                return self.snapshot
            path = self.cache_dir / "stepfun.json"
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if (cached.get("source_url") == STEP_URL
                        and 0 <= time.time() - cached["checked_epoch"] < 86400
                        and cached.get("prices")):
                    self.snapshot = cached
                    self.next_check = cached["checked_epoch"] + 86400
                    return cached
            except (OSError, ValueError, KeyError, TypeError):
                pass
            # No trustworthy current source means no amount, not a zero price.
            self.snapshot = None
            self.next_check = time.time() + 300
            try:
                async with httpx.AsyncClient(timeout=8, transport=self.transport, follow_redirects=False) as client:
                    response = await client.get(STEP_URL)
                    response.raise_for_status()
                if len(response.content) > 1000000:
                    return None
                prices = parse_step_prices(response.text)
                if not prices:
                    return None
                now = time.time()
                snapshot = {"source_url": STEP_URL, "checked_epoch": now,
                            "checked_at": datetime.now(timezone.utc).isoformat(),
                            "source_sha256": hashlib.sha256(response.content).hexdigest(), "prices": prices}
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".next")
                temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
                os.replace(temporary, path)
                self.snapshot = snapshot
                self.next_check = now + 86400
                return snapshot
            except (httpx.HTTPError, OSError):
                logger.warning("Official StepFun pricing unavailable; monetary estimates omitted")
                return None

    async def attach(self, records: list[dict]) -> list[dict]:
        # Daily DeepSeek aggregates lack peak/off-peak timing. Do not guess.
        snapshot = await self._step_snapshot() if any(r.get("provider_id") == "stepfun" for r in records) else None
        result = []
        for record in records:
            row = dict(record)
            price = snapshot["prices"].get(row["model"]) if snapshot and row.get("provider_id") == "stepfun" else None
            amount = calculate_cost(row, price) if price else None
            if amount is not None:
                row["official_cost"] = {"amount": str(amount), "currency": "CNY",
                    "source_url": snapshot["source_url"], "checked_at": snapshot["checked_at"],
                    "unit_prices": price, "basis": "current_official_reference"}
            result.append(row)
        return result
