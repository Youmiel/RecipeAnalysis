from __future__ import annotations

import struct

from ra.inputs.mappings import MojangMappings
from ra.inputs.remap import parse_constant_pool, remap_class_bytes


def _utf8(text: str) -> tuple[int, bytes]:
    payload = text.encode("utf-8")
    return 1, struct.pack(">H", len(payload)) + payload


def _class_entry(index: int) -> tuple[int, bytes]:
    return 7, struct.pack(">H", index)


def _build_class() -> bytes:
    """一个最小可解析的 class：类名 `a/B`，父类 `java/lang/Object`，一个字段 `f:Z`。"""
    entries = [
        None,
        _utf8("a/B"),          # 1
        _class_entry(1),       # 2  this
        _utf8("java/lang/Object"),  # 3
        _class_entry(3),       # 4  super
        _utf8("f"),            # 5
        _utf8("Z"),            # 6
    ]
    body = bytearray()
    body += struct.pack(">HHH", 0x0021, 2, 4)  # access / this / super
    body += struct.pack(">H", 0)  # interfaces
    body += struct.pack(">H", 1)  # fields
    body += struct.pack(">HHHH", 0x0002, 5, 6, 0)  # public f:Z，无属性
    body += struct.pack(">H", 0)  # methods
    body += struct.pack(">H", 0)  # attributes

    out = bytearray(b"\xca\xfe\xba\xbe")
    out += struct.pack(">HH", 0, 52)
    out += struct.pack(">H", len(entries))
    for entry in entries[1:]:
        assert entry is not None
        out += bytes([entry[0]]) + entry[1]
    out += body
    return bytes(out)


def _empty_mappings() -> MojangMappings:
    return MojangMappings(version="", sha1="", classes={}, fields={}, methods={})


def _field_names(data: bytes) -> list[str]:
    pool = parse_constant_pool(data)
    base = pool.end_offset
    interface_count = struct.unpack_from(">H", data, base + 6)[0]
    offset = base + 8 + 2 * interface_count
    count = struct.unpack_from(">H", data, offset)[0]
    offset += 2
    names: list[str] = []
    for _ in range(count):
        name_index = struct.unpack_from(">H", data, offset + 2)[0]
        attribute_count = struct.unpack_from(">H", data, offset + 6)[0]
        names.append(pool.utf8(name_index).decode("utf-8"))
        offset += 8
        for _ in range(attribute_count):
            length = struct.unpack_from(">I", data, offset + 2)[0]
            offset += 6 + length
    return names


def _class_names(data: bytes) -> set[str]:
    pool = parse_constant_pool(data)
    return {
        pool.name_of(index)
        for index in range(1, len(pool))
        if pool.entries[index] is not None and pool.entries[index][0] == 7
    }


def test_empty_mapping_keeps_bytes_identical() -> None:
    original = _build_class()
    mapped, stats = remap_class_bytes(original, _empty_mappings(), {})
    assert mapped == original
    assert stats == {"classes": 0, "members": 0}


def test_class_and_field_names_are_replaced() -> None:
    mappings = MojangMappings(
        version="",
        sha1="",
        classes={"a/B": "x/Y"},
        fields={("a/B", "f", "Z"): "flag"},
        methods={},
    )
    mapped, stats = remap_class_bytes(_build_class(), mappings, {})

    assert "x/Y" in _class_names(mapped)
    assert "a/B" not in _class_names(mapped)
    # 父类不在映射里，必须保持原样。
    assert "java/lang/Object" in _class_names(mapped)
    assert _field_names(mapped) == ["flag"]
    assert stats["classes"] == 1
    assert stats["members"] == 1
    # 追加的新条目必须让 constant_pool_count 跟着变大，否则下标越界。
    assert len(parse_constant_pool(mapped)) > len(parse_constant_pool(_build_class()))
