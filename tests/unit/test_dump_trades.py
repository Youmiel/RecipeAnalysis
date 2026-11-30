from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ra.adapters.dump_trades import add_trades
from ra.facts import FactStore


def _document() -> dict:
    return {
        "minecraft:farmer": {
            "1": [
                {
                    "shape": "EmeraldForItems",
                    "cost_a": {"item": "minecraft:wheat", "count": 20},
                    "cost_b": None,
                    "result": {"item": "minecraft:emerald", "count": 1},
                    "max_uses": 16,
                    "xp": 2,
                    "price_multiplier": 0.05,
                    "give_variant": None,
                    "pay_variant": None,
                    "price_random": False,
                    "source": "offer",
                },
                {
                    "shape": "EnchantBookForEmeralds",
                    "cost_a": {"item": "minecraft:emerald", "count": 13},
                    "cost_b": {"item": "minecraft:book", "count": 1},
                    "result": {"item": "minecraft:enchanted_book", "count": 1},
                    "max_uses": 12,
                    "xp": 15,
                    "price_multiplier": 0.2,
                    "give_variant": "随机附魔",
                    "pay_variant": "数量随附魔等级浮动",
                    "price_random": True,
                    "source": "offer",
                },
            ]
        },
        "minecraft:wandering_trader": {
            "1": [
                {
                    "shape": "ItemsForEmeralds",
                    "cost_a": {"item": "minecraft:emerald", "count": 1},
                    "cost_b": None,
                    "result": {"item": "minecraft:sea_pickle", "count": 2},
                    "max_uses": 5,
                    "xp": 1,
                    "price_multiplier": 0.05,
                    "give_variant": None,
                    "pay_variant": None,
                    "price_random": False,
                    "source": "offer",
                }
            ]
        },
    }


def _store(data: dict) -> tuple[FactStore, int]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "trades.json").write_text(json.dumps(data), encoding="utf-8")
        store = FactStore(label="x")
        count = add_trades(store, root, "x")
    return store, count


def test_offers_become_yield_links_with_dump_provenance() -> None:
    store, count = _store(_document())
    assert count == 3
    facts = store.of_kind("code_link")
    assert all(fact.prov.input == "dump" for fact in facts)

    first = facts[0].payload
    assert first["idiom"] == "villager_trades"
    assert first["link"]["head"] == "item:minecraft:emerald"
    assert first["link"]["inputs"] == ["assume:villager_trade", "item:minecraft:wheat"]
    assert first["meta"]["pay_counts"] == [20]
    assert first["meta"]["give_count"] == 1
    assert first["meta"]["profession"] == "farmer"
    assert "give_variant" not in first["meta"]


def test_wandering_trader_uses_its_own_assumption() -> None:
    store, _ = _store(_document())
    wandering = [
        fact for fact in store.of_kind("code_link")
        if fact.payload["meta"]["profession"] == "wandering_trader"
    ]
    assert len(wandering) == 1
    assert wandering[0].payload["link"]["inputs"][0] == "assume:wandering_trader"


def test_random_price_and_variants_are_carried_through() -> None:
    store, _ = _store(_document())
    book = [
        fact for fact in store.of_kind("code_link")
        if fact.payload["meta"]["shape"] == "EnchantBookForEmeralds"
    ][0]
    meta = book.payload["meta"]
    assert meta["price_random"] is True
    assert meta["give_variant"] == "随机附魔"
    assert meta["pay_variant"] == "数量随附魔等级浮动"
    assert meta["pay_counts"] == [13, 1]


def test_artifact_is_registered_in_ledger() -> None:
    store, _ = _store(_document())
    files = [row.file for row in store.ledger.rows]
    assert any(name.endswith("trades.json") for name in files)
