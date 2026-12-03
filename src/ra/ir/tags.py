"""标签成员表：按注册表索引，递归展开嵌套。

`tag` 节点在 IR 里只有一个含义：**「其中有任一个」**。
`bridge/tag` 把成员编成 `tag ← item`，所以 tag 为真当且仅当某个成员为真。

但「放置/掉落时从 tag 里随机取一个」是**另一种**语义：tag 为真之后，
每个成员都可能产出。这种情形不能用 `tag ← item` 反推，必须显式展开成
`item ← ...`（每个成员各一条）。

存在性语义给出依据：随机选择意味着每个成员被选中的概率非零，
世界无限，于是每个成员都可能在某处出现。这与「定义了就是有」是同一条语义。

两处用到展开：`families/worldgen`（方块标签放置）、`families/loot`（掉落标签）。
抽到这里是为了不让两份实现漂移——早先它们各自漏过不同的写法。
"""

from __future__ import annotations

from datapack_canon.pack.tag import TagTable, normalize_row

from ..facts import Fact


class TagMembers:
    """`{注册表 → {标签 → 成员集合}}`，成员已递归展开。

    归一与展开在 `datapack_canon.pack.tag.TagTable`；`members` 返回展开后的集合。
    """

    def __init__(self, tag_facts: list[Fact]) -> None:
        rows = [
            row
            for row in (normalize_row(fact.payload) for fact in tag_facts)
            if row is not None
        ]
        self._table = TagTable(rows)

    def members(self, registry: str, tag_id: str) -> set[str]:
        """`registry` 可带命名空间。标签不存在时返回空集合。"""
        return set(self._table.expand(registry, tag_id))

    def has(self, registry: str, tag_id: str) -> bool:
        return self._table.has(registry, tag_id)
