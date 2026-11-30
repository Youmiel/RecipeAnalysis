"""运行期 dump 与现有源码解析结果的对账。

不改任何事实，只回答一个问题：源码侧的规则错多少、朝哪个方向错。
两边都摊成可比较的键：

- 方块：`id → (hardness, explosion_resistance, requires_correct_tool)`
- 交易：`(职业, 等级, 形态, 所得物品, 所得数量, 支付物品, 支付数量)`

交易只比 `villager_trades` idiom 产出的链接；数据包侧的交易事实不在比较范围，
它们的来源本来就不同。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

TRADE_IDIOM = "villager_trades"
SAMPLE_LIMIT = 20
FLOAT_DIGITS = 6

# 这两类的价格在 `getOffer` 里按附魔等级随机上浮，构造参数只是下界。
# 与源码解析比对时只比支付物种类，不比数量。
RANDOM_PRICE_SHAPES = ("EnchantedItemForEmeralds", "EnchantBookForEmeralds")


def _iter_jsonl(path: Path) -> Iterable[dict]:
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _strip_namespace(value: str | None) -> str | None:
    if value is None:
        return None
    return value.removeprefix("minecraft:")


def _round(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, FLOAT_DIGITS)
    return value


def load_fact_blocks(facts_dir: Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for fact in _iter_jsonl(facts_dir / "mining.jsonl"):
        payload = fact.get("payload") or {}
        if payload.get("form") != "block":
            continue
        block = payload.get("block")
        if not block:
            continue
        rows[_strip_namespace(block)] = {
            "hardness": payload.get("hardness"),
            "explosion_resistance": payload.get("explosion_resistance"),
            "requires_correct_tool": payload.get("requires_correct_tool"),
        }
    return rows


def load_fact_trades(facts_dir: Path) -> dict[tuple, dict[tuple, int]]:
    rows: dict[tuple, dict[tuple, int]] = {}
    for fact in _iter_jsonl(facts_dir / "code_link.jsonl"):
        payload = fact.get("payload") or {}
        if payload.get("idiom") != TRADE_IDIOM:
            continue
        link = payload.get("link") or {}
        meta = payload.get("meta") or {}
        if link.get("kind") != "yield" or "profession" not in meta:
            continue
        head = _strip_namespace(str(link.get("head") or "").removeprefix("item:"))
        pays = tuple(
            _strip_namespace(str(item).removeprefix("item:"))
            for item in link.get("inputs") or ()
            if not str(item).startswith("assume:")
        )
        key = (
            meta.get("profession"),
            meta.get("level"),
            meta.get("shape"),
            head,
            meta.get("give_count"),
            pays,
        )
        counts = tuple(meta.get("pay_counts") or ())
        bucket = rows.setdefault(key, {})
        bucket[counts] = bucket.get(counts, 0) + 1
    return rows


def load_dump_trades(path: Path) -> dict[tuple, dict[tuple, int]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    rows: dict[tuple, dict[tuple, int]] = {}
    for profession, levels in sorted(doc.items()):
        for level_text, offers in sorted(levels.items(), key=lambda item: int(item[0])):
            for offer in offers:
                result = offer.get("result")
                cost_a = offer.get("cost_a")
                cost_b = offer.get("cost_b")
                if result is None:
                    continue
                pays = tuple(
                    _strip_namespace(stack["item"])
                    for stack in (cost_a, cost_b)
                    if stack is not None
                )
                counts = tuple(
                    stack["count"] for stack in (cost_a, cost_b) if stack is not None
                )
                key = (
                    _strip_namespace(profession),
                    int(level_text),
                    offer.get("shape"),
                    _strip_namespace(result.get("item")),
                    result.get("count"),
                    pays,
                )
                bucket = rows.setdefault(key, {})
                bucket[counts] = bucket.get(counts, 0) + 1
    return rows


def _block_report(dump: dict, facts: dict) -> dict:
    dump_ids = set(dump)
    fact_ids = set(facts)
    mismatches: list[dict] = []
    for block in sorted(dump_ids & fact_ids):
        left = dump[block]
        right = facts[block]
        for field in ("hardness", "explosion_resistance", "requires_correct_tool"):
            if _round(left.get(field)) != _round(right.get(field)):
                mismatches.append(
                    {
                        "block": block,
                        "field": field,
                        "dump": left.get(field),
                        "facts": right.get(field),
                    }
                )
    return {
        "dump_count": len(dump_ids),
        "facts_count": len(fact_ids),
        "missing_in_facts": sorted(dump_ids - fact_ids)[:SAMPLE_LIMIT],
        "missing_in_dump": sorted(fact_ids - dump_ids)[:SAMPLE_LIMIT],
        "missing_in_facts_count": len(dump_ids - fact_ids),
        "missing_in_dump_count": len(fact_ids - dump_ids),
        "field_mismatches": mismatches,
        "field_mismatch_count": len(mismatches),
    }


def _trade_report(dump: dict, facts: dict) -> dict:
    dump_keys = set(dump)
    fact_keys = set(facts)
    dump_count = sum(sum(bucket.values()) for bucket in dump.values())
    fact_count = sum(sum(bucket.values()) for bucket in facts.values())
    only_dump = sorted(dump_keys - fact_keys)
    only_facts = sorted(fact_keys - dump_keys)

    count_differences: list[dict] = []
    random_priced: list[dict] = []
    for key in sorted(dump_keys & fact_keys):
        if dump[key] == facts[key]:
            continue
        item = {
            "key": list(map(str, key)),
            "dump_counts": sorted(dump[key]),
            "facts_counts": sorted(facts[key]),
        }
        if key[2] in RANDOM_PRICE_SHAPES:
            random_priced.append(item)
        else:
            count_differences.append(item)

    return {
        "dump_count": dump_count,
        "facts_count": fact_count,
        "dump_only": len(only_dump),
        "facts_only": len(only_facts),
        "dump_only_samples": [list(map(str, key)) for key in only_dump[:SAMPLE_LIMIT]],
        "facts_only_samples": [list(map(str, key)) for key in only_facts[:SAMPLE_LIMIT]],
        "count_differences": count_differences[:SAMPLE_LIMIT],
        "count_difference_count": len(count_differences),
        "random_price_differences": random_priced[:SAMPLE_LIMIT],
        "random_price_difference_count": len(random_priced),
    }


@dataclass(frozen=True)
class DumpDiff:
    blocks: dict
    trades: dict | None

    def as_json(self) -> dict:
        return {"blocks": self.blocks, "trades": self.trades}

    def lines(self) -> list[str]:
        blocks = self.blocks
        out = [
            "方块  dump={dump} 源码={facts}  仅 dump {a} 条，仅源码 {b} 条，字段不同 {c} 处".format(
                dump=blocks["dump_count"],
                facts=blocks["facts_count"],
                a=blocks["missing_in_facts_count"],
                b=blocks["missing_in_dump_count"],
                c=blocks["field_mismatch_count"],
            )
        ]
        if self.trades is not None:
            trades = self.trades
            out.append(
                "交易  dump={dump} 源码={facts}  仅 dump {a} 条，仅源码 {b} 条，"
                "数量不同 {c} 条，随机价格差异 {d} 条".format(
                    dump=trades["dump_count"],
                    facts=trades["facts_count"],
                    a=trades["dump_only"],
                    b=trades["facts_only"],
                    c=trades["count_difference_count"],
                    d=trades["random_price_difference_count"],
                )
            )
        for item in blocks["field_mismatches"][:SAMPLE_LIMIT]:
            out.append(
                "  字段差异 {block}.{field}: dump={dump} 源码={facts}".format(**item)
            )
        if self.trades is not None:
            for key in self.trades["dump_only_samples"]:
                out.append("  仅 dump: " + " | ".join(key))
            for key in self.trades["facts_only_samples"]:
                out.append("  仅源码: " + " | ".join(key))
            for item in self.trades["count_differences"][:SAMPLE_LIMIT]:
                out.append(
                    "  数量差异 "
                    + " | ".join(item["key"])
                    + f"：dump={item['dump_counts']} 源码={item['facts_counts']}"
                )
        return out


def compare(dump_blocks: Path, dump_trades: Path | None, facts_dir: Path) -> DumpDiff:
    raw_blocks = json.loads(dump_blocks.read_text(encoding="utf-8"))
    if not isinstance(raw_blocks, dict):
        raise ValueError(f"{dump_blocks} 顶层不是对象")
    dump_block_rows = {_strip_namespace(key): value for key, value in raw_blocks.items()}
    trades = None
    if dump_trades is not None and dump_trades.is_file():
        trades = _trade_report(load_dump_trades(dump_trades), load_fact_trades(facts_dir))
    return DumpDiff(
        blocks=_block_report(dump_block_rows, load_fact_blocks(facts_dir)),
        trades=trades,
    )
