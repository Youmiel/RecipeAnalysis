"""反编译源码侧提取的单元测试。

用真实的反编译源码片段（已脱敏、只保留结构）验证解析器，不依赖输入包。
集成测试另有一组，跑真实输入包。
"""

from __future__ import annotations

import unittest

from ra.adapters.source.index import ANCHORS, build_index
from ra.adapters.source.javatext import (
    find_constructor_calls,
    find_method_body,
    java_ident,
    split_args,
    strip_comments,
)
from ra.adapters.source.lootconstants import LootConstants

BUILTIN_263 = """
package net.minecraft.world.level.storage.loot;

public class BuiltInLootTables {
    public static final ResourceKey<LootTable> SHEAR_SHEEP = BuiltInLootTables.register("shearing/sheep");
    public static final ColorCollection<ResourceKey<LootTable>> SHEAR_DYED_SHEEP = ColorCollection.NAMES.map(color -> BuiltInLootTables.register("shearing/sheep/" + color));
    public static final ResourceKey<LootTable> CHICKEN_LAY = BuiltInLootTables.register("gameplay/chicken_lay");
}
"""

BUILTIN_1182 = """
public class BuiltInLootTables {
    public static final ResourceLocation EMPTY = new ResourceLocation("empty");
    public static final ResourceLocation SPAWN_BONUS_CHEST = BuiltInLootTables.register("chests/spawn_bonus_chest");
}
"""

COLOR_COLLECTION_DEF = """
public final class ColorCollection<T> {
    public static final ColorCollection<DyeColor> VALUES = new ColorCollection<DyeColor>(DyeColor.WHITE, DyeColor.ORANGE, DyeColor.MAGENTA);
    public static final ColorCollection<String> NAMES = VALUES.map(DyeColor::getName);
}
"""


class LootConstantTest(unittest.TestCase):
    def test_single_constant_263(self) -> None:
        from ra.adapters.source import lootconstants

        constants = lootconstants._parse_colors_from_text(COLOR_COLLECTION_DEF)
        self.assertEqual(constants, ["white", "orange", "magenta"])

        text = strip_comments(BUILTIN_263)
        single = dict(lootconstants.SINGLE.findall(text))
        self.assertEqual(single["SHEAR_SHEEP"], "shearing/sheep")

    def test_color_collection_expands(self) -> None:
        from ra.adapters.source import lootconstants

        text = strip_comments(BUILTIN_263)
        found = lootconstants.COLOR_COLLECTION.findall(text)
        self.assertEqual(len(found), 1)
        name, prefix = found[0]
        self.assertEqual(name, "SHEAR_DYED_SHEEP")
        self.assertEqual(prefix, "shearing/sheep/")

    def test_legacy_type_is_resource_location(self) -> None:
        from ra.adapters.source import lootconstants

        text = strip_comments(BUILTIN_1182)
        single = dict(lootconstants.SINGLE.findall(text))
        self.assertEqual(single["SPAWN_BONUS_CHEST"], "chests/spawn_bonus_chest")

    def test_expand_single_returns_one(self) -> None:
        constants = LootConstants(
            single={"SHEAR_SHEEP": "shearing/sheep"},
            collections={"SHEAR_DYED_SHEEP": ["shearing/sheep/white"]},
            colors=["white"],
        )
        self.assertEqual(constants.expand("SHEAR_SHEEP"), ["minecraft:shearing/sheep"])
        self.assertEqual(constants.expand("SHEAR_DYED_SHEEP"), ["minecraft:shearing/sheep/white"])
        self.assertEqual(constants.expand("UNKNOWN"), [])


class JavaTextTest(unittest.TestCase):
    def test_strip_comments_keeps_strings(self) -> None:
        text = 'a(); // note "x"\n/* block "y" */ b("keep // this");'
        out = strip_comments(text)
        self.assertNotIn("note", out)
        self.assertIn("keep // this", out)

    def test_find_method_body(self) -> None:
        text = "public void shear(SoundSource s) {\n  a();\n  b();\n}\n"
        body = find_method_body(text, r"public\s+void\s+shear\s*\(")
        self.assertIsNotNone(body)
        self.assertIn("a();", body)

    def test_split_args_handles_nesting(self) -> None:
        self.assertEqual(
            split_args('Items.WHEAT, 20, new ItemStack(Items.A, 2), "a,b"'),
            ["Items.WHEAT", "20", "new ItemStack(Items.A, 2)", '"a,b"'],
        )

    def test_find_constructor_calls(self) -> None:
        text = "x = new EmeraldForItems(Items.WHEAT, 20, 16, 2);"
        calls = find_constructor_calls(text, "EmeraldForItems")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0], "Items.WHEAT")
        self.assertEqual(len(calls[0].args), 4)

    def test_java_ident(self) -> None:
        self.assertEqual(java_ident("Items.WHEAT"), "wheat")
        self.assertEqual(java_ident("Blocks.OAK_PLANKS"), "oak_planks")
        self.assertIsNone(java_ident("someLocal"))


class AnchorPrecisionTest(unittest.TestCase):
    """锚点必须精确到调用形态。裸类名命中会把 import 也当成获取关系。"""

    def test_type_reference_is_not_an_anchor(self) -> None:
        import re

        import_only = "import net.minecraft.world.level.storage.loot.LootTable;\n"
        for name, (pattern, _) in ANCHORS.items():
            self.assertIsNone(
                re.search(pattern, import_only), f"锚点 {name} 误命中 import 语句"
            )

    def test_real_call_is_detected(self) -> None:
        import re

        call = "this.dropFromShearingLootTable(level, BuiltInLootTables.SHEAR_SHEEP, tool, cb);"
        self.assertIsNotNone(re.search(ANCHORS["loot_table_call"][0], call))
        self.assertIsNotNone(re.search(ANCHORS["loot_table_key"][0], call))
