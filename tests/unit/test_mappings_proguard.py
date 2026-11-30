from __future__ import annotations

import pytest

from ra.errors import InputError
from ra.inputs.mappings import parse_proguard

TEXT = """
# 文件头注释必须忽略
net.minecraft.world.level.block.state.BlockState -> cov:
net.minecraft.core.BlockPos -> gp:
    int x -> a
    int z -> c
net.minecraft.server.Bootstrap -> yv:
    void bootStrap() -> a
    net.minecraft.world.level.block.state.BlockState getBlockState(net.minecraft.core.BlockPos) -> a
    1:1:boolean requiresCorrectToolForDrops() -> s
    boolean requiresCorrectToolForDrops -> l
    net.minecraft.core.BlockPos[] positions -> b
"""


def test_classes_and_members_are_keyed_by_obfuscated_names() -> None:
    mappings = parse_proguard(TEXT, version="1.18.2", sha1="abc")

    assert mappings.class_name("yv") == "net/minecraft/server/Bootstrap"
    assert mappings.class_name("cov") == "net/minecraft/world/level/block/state/BlockState"
    # 未登记的类原样返回：java.* 与未被混淆的类都走这条路。
    assert mappings.class_name("java/lang/Object") == "java/lang/Object"

    assert mappings.methods[("yv", "a", "()V")] == "bootStrap"
    assert mappings.methods[("yv", "a", "(Lgp;)Lcov;")] == "getBlockState"
    # 行号前缀 `1:1:` 必须剥掉，否则类型会解析成数字。
    assert mappings.methods[("yv", "s", "()Z")] == "requiresCorrectToolForDrops"

    assert mappings.fields[("yv", "l", "Z")] == "requiresCorrectToolForDrops"
    assert mappings.fields[("yv", "b", "[Lgp;")] == "positions"
    assert mappings.fields[("gp", "a", "I")] == "x"


def test_class_line_without_colon_is_rejected() -> None:
    with pytest.raises(InputError, match="不以冒号结尾"):
        parse_proguard("net.minecraft.Foo -> a\n")


def test_member_line_without_arrow_is_rejected() -> None:
    with pytest.raises(InputError, match="缺 `->`"):
        parse_proguard("net.minecraft.Foo -> a:\n    void bar()\n")


def test_empty_mapping_is_rejected() -> None:
    with pytest.raises(InputError, match="没有任何类映射"):
        parse_proguard("# 只有注释\n")
