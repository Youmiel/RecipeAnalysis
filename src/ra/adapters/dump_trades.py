"""运行期交易表 → `code_link` 事实。

1.18.2 的交易表硬编码在 `VillagerTrades` 里，源码侧要靠类名与实参位置推断；
运行期取值直接调 `ItemListing.getOffer`，支付物、数量与经验值由 jar 决定。

事实形状与源码 idiom 完全一致，IR 不感知来源差异。差别只有两处：

- `prov.input = dump`：产物是 `.cache/` 里的取值结果，复算锚点是 `.dump.json`
  里记的 jar、映射与主类源码摘要。
- 附魔书的价格在 `getOffer` 里随机生成，`price_random` 标明这一条的数量是
  一个运行期实例，不是构造参数。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..errors import InputError
from ..facts import Fact, FactStore, LedgerStatus, Prov
from .base import record

FAMILY = "dump/trades"
ARTIFACT = "trades.json"

# 两类假设节点与数据包侧一致：流浪商人随机生成、不补货，单列一条。
WANDERING_PROFESSION = "wandering_trader"


def _assumption(profession: str) -> str:
    if profession == WANDERING_PROFESSION:
        return "assume:wandering_trader"
    return "assume:villager_trade"


def _stack_item(stack: object) -> str | None:
    if not isinstance(stack, dict):
        return None
    item = stack.get("item")
    if not isinstance(item, str):
        return None
    return item.removeprefix("minecraft:")


def _to_fact(offer: dict, profession: str, level: int, path: Path, index: int) -> Fact | None:
    result = offer.get("result")
    head = _stack_item(result)
    if head is None:
        return None

    pays = [cost for cost in (offer.get("cost_a"), offer.get("cost_b")) if isinstance(cost, dict)]
    pay_items = [item for item in (_stack_item(cost) for cost in pays) if item]

    meta: dict = {
        "profession": profession,
        "level": level,
        "give_count": result.get("count"),
        "pay_counts": [cost.get("count") for cost in pays],
        "shape": offer.get("shape"),
    }
    for key in ("xp", "max_uses", "price_multiplier"):
        value = offer.get(key)
        if value is not None:
            meta[key] = value
    if offer.get("give_variant"):
        meta["give_variant"] = offer["give_variant"]
    if offer.get("pay_variant"):
        meta["pay_variant"] = offer["pay_variant"]
    if offer.get("price_random"):
        meta["price_random"] = True

    link = {
        "head": f"item:minecraft:{head}",
        "kind": "yield",
        "via": [],
        "inputs": [_assumption(profession), *[f"item:minecraft:{item}" for item in pay_items]],
        "soft": [],
    }
    return Fact(
        kind="code_link",
        payload={"idiom": "villager_trades", "link": link, "meta": meta},
        prov=Prov(input="dump", file=str(path), ptr=f"{profession}/{level}/{index}"),
    )


def add_trades(store: FactStore, dump_root: Path, label: str) -> int:
    """把 dump 产物读成事实。有程序却缺产物属管道损坏，直接报错。"""
    path = dump_root / ARTIFACT
    if not path.is_file():
        raise InputError(f"运行期取值产物缺失：{path}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise InputError(f"{path} 顶层不是对象")

    count = 0
    unresolved = 0
    for profession_raw, levels in sorted(doc.items()):
        profession = str(profession_raw).removeprefix("minecraft:")
        for level_text, offers in sorted(levels.items(), key=lambda item: int(item[0])):
            for index, offer in enumerate(offers):
                fact = _to_fact(offer, profession, int(level_text), path, index)
                if fact is None:
                    unresolved += 1
                    continue
                store.add(fact)
                count += 1

    note = f"{count} 条交易"
    if unresolved:
        note += f"，{unresolved} 条没有货品未入事实"
    record(
        store,
        f"dump/{label}/{ARTIFACT}",
        FAMILY,
        status=LedgerStatus.CLASSIFIED_SKIP,
        rule="运行期取值产物，事实逐条记在 code_link 上",
        note=note,
    )
    return count
