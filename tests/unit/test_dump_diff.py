from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ra.report.dump_diff import compare


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _mining(block: str, hardness: float, resistance: float, requires: bool) -> dict:
    return {
        "kind": "mining",
        "payload": {
            "form": "block",
            "block": block,
            "hardness": hardness,
            "explosion_resistance": resistance,
            "requires_correct_tool": requires,
        },
    }


def _trade(
    profession: str,
    level: int,
    shape: str,
    give: str,
    pay: list[str],
    counts: list[int],
) -> dict:
    return {
        "kind": "code_link",
        "payload": {
            "idiom": "villager_trades",
            "link": {
                "head": f"item:minecraft:{give}",
                "kind": "yield",
                "inputs": ["assume:villager_trade", *[f"item:minecraft:{item}" for item in pay]],
            },
            "meta": {
                "profession": profession,
                "level": level,
                "shape": shape,
                "give_count": 1,
                "pay_counts": counts,
            },
        },
    }


def test_blocks_and_trades_are_classified() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        facts = root / "facts"
        _write_jsonl(
            facts / "mining.jsonl",
            [
                _mining("minecraft:stone", 1.5, 6.0, True),
                _mining("minecraft:dirt", 0.5, 0.5, False),
            ],
        )
        _write_jsonl(
            facts / "code_link.jsonl",
            [
                _trade("farmer", 1, "EmeraldForItems", "emerald", ["wheat"], [20]),
                _trade("farmer", 1, "EmeraldForItems", "emerald", ["potato"], [26]),
                _trade(
                    "armorer",
                    1,
                    "EnchantedItemForEmeralds",
                    "diamond_boots",
                    ["emerald"],
                    [8],
                ),
            ],
        )

        blocks = {
            "minecraft:stone": {
                "hardness": 1.5,
                "explosion_resistance": 6.0,
                "requires_correct_tool": True,
            },
            "minecraft:dirt": {
                "hardness": 0.6,
                "explosion_resistance": 0.5,
                "requires_correct_tool": False,
            },
            "minecraft:grass_block": {
                "hardness": 0.6,
                "explosion_resistance": 0.6,
                "requires_correct_tool": False,
            },
        }
        trades = {
            "minecraft:farmer": {
                "1": [
                    {
                        "shape": "EmeraldForItems",
                        "cost_a": {"item": "minecraft:wheat", "count": 20},
                        "cost_b": None,
                        "result": {"item": "minecraft:emerald", "count": 1},
                    },
                    {
                        "shape": "EmeraldForItems",
                        "cost_a": {"item": "minecraft:potato", "count": 25},
                        "cost_b": None,
                        "result": {"item": "minecraft:emerald", "count": 1},
                    },
                    {
                        "shape": "EmeraldForItems",
                        "cost_a": {"item": "minecraft:carrot", "count": 10},
                        "cost_b": None,
                        "result": {"item": "minecraft:emerald", "count": 1},
                    },
                ]
            },
            "minecraft:armorer": {
                "1": [
                    {
                        "shape": "EnchantedItemForEmeralds",
                        "cost_a": {"item": "minecraft:emerald", "count": 26},
                        "cost_b": None,
                        "result": {"item": "minecraft:diamond_boots", "count": 1},
                    }
                ]
            },
        }
        (root / "blocks.json").write_text(json.dumps(blocks), encoding="utf-8")
        (root / "trades.json").write_text(json.dumps(trades), encoding="utf-8")

        report = compare(root / "blocks.json", root / "trades.json", facts).as_json()

    assert report["blocks"]["dump_count"] == 3
    assert report["blocks"]["facts_count"] == 2
    assert report["blocks"]["missing_in_facts"] == ["grass_block"]
    assert report["blocks"]["missing_in_dump_count"] == 0
    assert report["blocks"]["field_mismatch_count"] == 1
    assert report["blocks"]["field_mismatches"][0]["field"] == "hardness"

    assert report["trades"]["dump_count"] == 4
    assert report["trades"]["facts_count"] == 3
    assert report["trades"]["dump_only"] == 1
    assert report["trades"]["facts_only"] == 0
    # 数量差异只算非随机价格的两类；附魔类进 random_price_differences。
    assert report["trades"]["count_difference_count"] == 1
    assert report["trades"]["random_price_difference_count"] == 1
