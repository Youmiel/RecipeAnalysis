"""挖掘机制提取的单元测试（不读输入包）。

只钉判据，不钉版本数值：合成一段最小 Java 片段，验证
「`Properties` 链怎么读」「集合注册怎么展开」「工具规则怎么切」。
"""

from __future__ import annotations

import unittest

from ra.adapters.source.idioms import mining as m


class FloatTest(unittest.TestCase):
    def test_accepts_java_float_literals(self) -> None:
        for token, expected in (
            ("1.5f", 1.5),
            ("2.0F", 2.0),
            ("0.0f", 0.0),
            ("-1.0f", -1.0),
            ("3", 3.0),
            ("(float)0.5f", 0.5),
        ):
            self.assertEqual(m._as_float(token), expected, token)

    def test_rejects_expressions(self) -> None:
        self.assertIsNone(m._as_float("x / 2.0f"))
        self.assertIsNone(m._as_float("Float.MAX_VALUE"))


class ConditionalRulesTest(unittest.TestCase):
    def test_if_return_rules(self) -> None:
        ctx = m._Ctx()
        ctx.blocks["COBWEB"] = m._Block("cobweb")
        ctx.tags["LEAVES"] = "leaves"
        body = (
            "if (blockState.is(Blocks.COBWEB)) { return 15.0f; }"
            "if (blockState.is(BlockTags.LEAVES) || material == Material.PLANT) { return 1.5f; }"
            "return 1.0f;"
        )
        notes: list[str] = []
        rules = m._if_return_rules(body, ctx, notes)
        self.assertEqual(notes, [])
        self.assertEqual(
            rules,
            [
                {"selector": "block:minecraft:cobweb", "speed": 15.0, "correct_for_drops": None},
                {"selector": "tag:minecraft:leaves", "speed": 1.5, "correct_for_drops": None},
                {"selector": "material:minecraft:plant", "speed": 1.5, "correct_for_drops": None},
            ],
        )


class ToolRuleTest(unittest.TestCase):
    def test_component_expression(self) -> None:
        props = (
            "new Item.Properties().durability(238)"
            ".component(DataComponents.TOOL, ShearsItem.createToolProperties())"
        )
        self.assertEqual(m._component_tool_expression(props), "ShearsItem.createToolProperties()")

    def test_rule_rules(self) -> None:
        ctx = m._Ctx()
        ctx.blocks["COBWEB"] = m._Block("cobweb")
        ctx.tags["SWORD_EFFICIENT"] = "sword_efficient"
        expr = (
            "new Tool(List.of("
            "Tool.Rule.minesAndDrops(HolderSet.direct(Blocks.COBWEB.builtInRegistryHolder()), 15.0f), "
            "Tool.Rule.overrideSpeed(registrationLookup.getOrThrow(BlockTags.SWORD_EFFICIENT), 1.5f)"
            "), 1.0f, 2, false)"
        )
        notes: list[str] = []
        default, rules = m._parse_tool_rules(expr, ctx, notes)
        self.assertEqual(notes, [])
        self.assertEqual(default, 1.0)
        self.assertEqual(
            rules,
            [
                {"selector": "block:minecraft:cobweb", "speed": 15.0, "correct_for_drops": True},
                {"selector": "tag:minecraft:sword_efficient", "speed": 1.5, "correct_for_drops": None},
            ],
        )


if __name__ == "__main__":
    unittest.main()
