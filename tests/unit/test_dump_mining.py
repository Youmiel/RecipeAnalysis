from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from ra.adapters.dump_mining import add_blocks
from ra.errors import InputError
from ra.facts import Fact, FactStore, Prov


def _blocks() -> dict:
    return {
        "minecraft:stone": {
            "hardness": 1.5,
            "explosion_resistance": 6.0,
            "requires_correct_tool": True,
        },
        "minecraft:dirt": {
            "hardness": 0.5,
            "explosion_resistance": 0.5,
            "requires_correct_tool": False,
        },
    }


def _run(data: dict, registry: list[str] | None = None) -> tuple[FactStore, int]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "blocks.json").write_text(json.dumps(data), encoding="utf-8")
        store = FactStore(label="x")
        if registry is not None:
            store.add(
                Fact(
                    kind="registry",
                    payload={"registry": "minecraft:block", "entries": registry},
                    prov=Prov(input="jar", file="reports/registries.json"),
                )
            )
        count = add_blocks(store, root, "x")
    return store, count


def test_blocks_become_mining_facts_with_dump_provenance() -> None:
    store, count = _run(_blocks())
    assert count == 2
    facts = store.of_kind("mining")
    assert all(fact.prov.input == "dump" for fact in facts)
    first = facts[0].payload
    assert first["form"] == "block"
    assert first["block"] == "minecraft:dirt"
    assert first["hardness"] == 0.5
    assert first["requires_correct_tool"] is False


def test_registry_mismatch_is_rejected() -> None:
    with pytest.raises(InputError, match="缺 1 个注册方块"):
        _run(_blocks(), registry=["minecraft:stone", "minecraft:dirt", "minecraft:grass_block"])


def test_extra_block_is_rejected() -> None:
    with pytest.raises(InputError, match="多出 1 个"):
        _run(_blocks(), registry=["minecraft:stone"])


def test_matching_registry_passes() -> None:
    store, count = _run(_blocks(), registry=["minecraft:stone", "minecraft:dirt"])
    assert count == 2
