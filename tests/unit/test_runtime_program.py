from __future__ import annotations

import pytest

from ra.errors import InputError
from ra.inputs.runtime import cache_key, program_for


def test_supported_program_is_registered() -> None:
    program = program_for("1.18.2")
    assert program.main_class == "dump.Dump1182"
    # 源码相对仓库根，不进 Python 包。
    assert program.source == "java/dump/Dump1182.java"
    assert "net/minecraft/server/Bootstrap" in program.required_classes
    assert program.outputs == ("blocks.json", "trades.json")


def test_block_only_program_has_its_own_outputs() -> None:
    program = program_for("26.3")
    assert program.main_class == "dump.Dump263"
    assert program.outputs == ("blocks.json",)


def test_unknown_label_explains_the_boundary() -> None:
    with pytest.raises(InputError, match="没有运行期 dump 程序"):
        program_for("1.16.5")


def test_cache_key_tracks_program_source() -> None:
    left = cache_key("jar", 17, "sha1", "dump.Dump1182", "aaa")
    right = cache_key("jar", 17, "sha1", "dump.Dump1182", "bbb")
    assert left != right
    # 同样的输入必须稳定，否则缓存永远命中不了。
    assert left == cache_key("jar", 17, "sha1", "dump.Dump1182", "aaa")
