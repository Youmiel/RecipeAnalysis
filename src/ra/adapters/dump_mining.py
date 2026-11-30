"""运行期方块属性 → `mining` 事实（`form = block`）。

工具规则、材料与进度公式仍在源码侧；这一条只接方块的三个数值，因为它们在
源码侧要展开 `Properties` 链与复制包装，是形态特例最集中的地方。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..errors import InputError
from ..facts import Fact, FactStore, LedgerStatus, Prov
from .base import record

FAMILY = "dump/mining"
ARTIFACT = "blocks.json"


def add_blocks(store: FactStore, dump_root: Path, label: str) -> int:
    path = dump_root / ARTIFACT
    if not path.is_file():
        raise InputError(f"运行期取值产物缺失：{path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise InputError(f"{path} 顶层不是对象")

    count = 0
    for block_id, data in sorted(doc.items()):
        if not isinstance(data, dict):
            raise InputError(f"{path} 的 {block_id} 不是对象")
        store.add(
            Fact(
                kind="mining",
                payload={
                    "form": "block",
                    "block": block_id,
                    "hardness": data.get("hardness"),
                    "explosion_resistance": data.get("explosion_resistance"),
                    "requires_correct_tool": data.get("requires_correct_tool"),
                },
                prov=Prov(input="dump", file=str(path), ptr=block_id),
            )
        )
        count += 1

    # 取值遍历整个注册表，覆盖面由构造保证；这里再与注册表事实对一次账，
    # 避免主类里筛选条件写错时静默少数。
    registry: set[str] | None = None
    for fact in store.of_kind("registry"):
        if (fact.payload or {}).get("registry") == "minecraft:block":
            registry = set(fact.payload.get("entries") or ())
            break
    if registry is not None:
        missing = sorted(registry - set(doc))
        extra = sorted(set(doc) - registry)
        if missing:
            raise InputError(
                f"取值缺 {len(missing)} 个注册方块，首个：{missing[0]}"
            )
        if extra:
            raise InputError(
                f"取值多出 {len(extra)} 个不在注册表的方块，首个：{extra[0]}"
            )

    record(
        store,
        f"dump/{label}/{ARTIFACT}",
        FAMILY,
        status=LedgerStatus.CLASSIFIED_SKIP,
        rule="运行期取值产物，方块属性逐条记在 mining 上",
        note=f"{count} 个方块",
    )
    return count
