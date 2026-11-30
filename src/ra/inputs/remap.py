"""把混淆 jar 换成官方映射里的名字。

只改两类常量池条目，其余字节原样保留：

- `Class`：类名换成 mojmap internal 名（数组描述符里的类名同改）
- `Fieldref` / `Methodref` / `InterfaceMethodref`：成员名与描述符换成 mojmap 名

新名字一律**追加**成新 `Utf8` / `NameAndType` 条目，不改已有条目。旧 `Utf8`
可能同时被字符串常量引用，就地改写会串味；追加则不存在共享问题，常量池下标
也不会移动。

成员映射只落在定义类上，所以查表要沿继承链走：`invokevirtual` 的 owner 是
调用点的静态类型，可能是子类或接口实现类。

不重写 `Signature`、`LocalVariableTable` 这类调试与泛型属性：它们不影响字节码
执行；dump 程序不读注解与泛型信息。`EnclosingMethod` 也保持原样，理由相同。
"""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..errors import InputError
from .mappings import MojangMappings

CLASS_TAG = 7
FIELDREF_TAG = 9
METHODREF_TAG = 10
INTERFACE_METHODREF_TAG = 11
NAME_AND_TYPE_TAG = 12
UTF8_TAG = 1

_REF_TAGS = (FIELDREF_TAG, METHODREF_TAG, INTERFACE_METHODREF_TAG)
_DESCRIPTOR_CLASS = re.compile(r"L([^;]+);")
# 泛型签名里的类型：`Lfoo/Bar<TT;>;` 只换 `foo/Bar`，尖括号里的内容原样保留。
_SIGNATURE_CLASS = re.compile(r"L([A-Za-z0-9_$/]+)(?=[<;])")

_VERSION_PREFIX = re.compile(r"^META-INF/versions/\d+/(.+)$")


@dataclass(frozen=True)
class ConstantPool:
    """常量池条目：`(tag, raw)`，raw 不含 tag 字节；索引 0 为空占位。"""

    entries: tuple[tuple[int, bytes] | None, ...]
    end_offset: int

    def __len__(self) -> int:
        return len(self.entries)

    def raw(self, index: int) -> bytes:
        if index <= 0 or index >= len(self.entries):
            raise InputError(f"常量池下标越界：{index}")
        entry = self.entries[index]
        if entry is None:
            raise InputError(f"常量池下标 {index} 落在 long/double 的第二槽")
        return entry[1]

    def tag(self, index: int) -> int:
        if index <= 0 or index >= len(self.entries):
            raise InputError(f"常量池下标越界：{index}")
        entry = self.entries[index]
        if entry is None:
            raise InputError(f"常量池下标 {index} 落在 long/double 的第二槽")
        return entry[0]

    def u2(self, index: int, offset: int = 0) -> int:
        raw = self.raw(index)
        return struct.unpack_from(">H", raw, offset)[0]

    def utf8(self, index: int) -> bytes:
        if self.tag(index) != UTF8_TAG:
            raise InputError(f"常量池下标 {index} 不是 Utf8 条目")
        raw = self.raw(index)
        length = struct.unpack_from(">H", raw, 0)[0]
        return raw[2 : 2 + length]

    def name_of(self, class_index: int) -> str:
        """`Class` 条目的类名（internal 形式）。"""
        return self.utf8(self.u2(class_index, 0)).decode("utf-8", "surrogateescape")


def parse_constant_pool(data: bytes) -> ConstantPool:
    if len(data) < 10 or data[:4] != b"\xca\xfe\xba\xbe":
        raise InputError("不是 Java class 文件（magic 不符）")
    count = struct.unpack_from(">H", data, 8)[0]
    offset = 10
    entries: list[tuple[int, bytes] | None] = [None]
    while len(entries) < count:
        tag = data[offset]
        offset += 1
        if tag == UTF8_TAG:
            length = struct.unpack_from(">H", data, offset)[0]
            size = 2 + length
        elif tag in (3, 4):  # Integer / Float
            size = 4
        elif tag in (5, 6):  # Long / Double，占两槽
            size = 8
        elif tag in (7, 8, 16, 19, 20):  # Class / String / MethodType / Module / Package
            size = 2
        elif tag in (9, 10, 11, 12, 17, 18):  # 引用与 NameAndType / Dynamic
            size = 4
        elif tag == 15:  # MethodHandle
            size = 3
        else:
            raise InputError(f"未知常量池 tag {tag}（偏移 {offset - 1}）")
        raw = data[offset : offset + size]
        if len(raw) != size:
            raise InputError("class 文件被截断（常量池越界）")
        entries.append((tag, raw))
        if tag in (5, 6):
            entries.append(None)
        offset += size
    return ConstantPool(entries=tuple(entries), end_offset=offset)


def hierarchy_of(data: bytes, pool: ConstantPool) -> dict[str, list[str]]:
    """`this` → `[super, interfaces...]`，全部用混淆 internal 名。"""
    base = pool.end_offset
    this_class = struct.unpack_from(">H", data, base + 2)[0]
    super_class = struct.unpack_from(">H", data, base + 4)[0]
    count = struct.unpack_from(">H", data, base + 6)[0]
    interfaces = struct.unpack_from(f">{count}H", data, base + 8) if count else ()

    name = pool.name_of(this_class)
    parents: list[str] = []
    if super_class:
        parents.append(pool.name_of(super_class))
    for index in interfaces:
        parents.append(pool.name_of(index))
    return {name: parents}


def remap_internal_name(name: str, mappings: MojangMappings) -> str:
    """`Class` 条目里的名字；数组描述符只换元素类型。"""
    if name.startswith("["):
        return _DESCRIPTOR_CLASS.sub(
            lambda match: "L" + mappings.class_name(match.group(1)) + ";", name
        )
    return mappings.class_name(name)


def remap_descriptor(desc: str, mappings: MojangMappings) -> str:
    return _DESCRIPTOR_CLASS.sub(
        lambda match: "L" + mappings.class_name(match.group(1)) + ";", desc
    )


def remap_signature(signature: str, mappings: MojangMappings) -> str:
    return _SIGNATURE_CLASS.sub(
        lambda match: "L" + mappings.class_name(match.group(1)), signature
    )


class _MemberLookup:
    """沿继承链查成员映射。"""

    def __init__(
        self,
        mappings: MojangMappings,
        hierarchy: dict[str, list[str]],
    ) -> None:
        self.mappings = mappings
        self.hierarchy = hierarchy
        self._cache: dict[tuple[str, str, str, bool], str] = {}

    def find(self, owner: str, name: str, desc: str, is_method: bool) -> str:
        key = (owner, name, desc, is_method)
        if key in self._cache:
            return self._cache[key]
        table = self.mappings.methods if is_method else self.mappings.fields
        seen: set[str] = set()
        stack = [owner]
        found = name
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            mapped = table.get((current, name, desc))
            if mapped is not None:
                found = mapped
                break
            stack.extend(self.hierarchy.get(current, ()))
        self._cache[key] = found
        return found


@dataclass(frozen=True)
class _Member:
    """`field_info` / `method_info` 的字节范围与两个下标。"""

    start: int
    name_offset: int
    end: int
    name_index: int
    desc_index: int


def _read_members(data: bytes, offset: int, count: int) -> tuple[list[_Member], int]:
    members: list[_Member] = []
    for _ in range(count):
        start = offset
        name_index = struct.unpack_from(">H", data, offset + 2)[0]
        desc_index = struct.unpack_from(">H", data, offset + 4)[0]
        attribute_count = struct.unpack_from(">H", data, offset + 6)[0]
        cursor = offset + 8
        for _ in range(attribute_count):
            length = struct.unpack_from(">I", data, cursor + 2)[0]
            cursor += 6 + length
        members.append(_Member(start, offset + 2, cursor, name_index, desc_index))
        offset = cursor
    return members, offset


def _read_attributes(data: bytes, offset: int) -> tuple[list[tuple[int, int, int]], int]:
    """类级属性：`(name_index, start, end)`。"""
    count = struct.unpack_from(">H", data, offset)[0]
    cursor = offset + 2
    attributes: list[tuple[int, int, int]] = []
    for _ in range(count):
        name_index = struct.unpack_from(">H", data, cursor)[0]
        length = struct.unpack_from(">I", data, cursor + 2)[0]
        attributes.append((name_index, cursor, cursor + 6 + length))
        cursor += 6 + length
    return attributes, cursor


def _partition(data: bytes, pool: ConstantPool):
    """把类文件剩下的部分切成「成员块之前 / 字段 / 方法 / 类属性」。"""
    base = pool.end_offset
    interfaces_count = struct.unpack_from(">H", data, base + 6)[0]
    fields_count_offset = base + 8 + 2 * interfaces_count
    fields_start = fields_count_offset + 2
    fields_count = struct.unpack_from(">H", data, fields_count_offset)[0]
    fields, fields_end = _read_members(data, fields_start, fields_count)
    methods_count_offset = fields_end
    methods_start = methods_count_offset + 2
    methods_count = struct.unpack_from(">H", data, methods_count_offset)[0]
    methods, attributes_start = _read_members(data, methods_start, methods_count)
    attributes, end = _read_attributes(data, attributes_start)
    return {
        "head": data[base:fields_start],
        "fields": fields,
        "between": data[fields_end:methods_start],
        "methods": methods,
        "attributes": attributes,
        "attributes_start": attributes_start,
        "tail": data[end:],
    }


def remap_class_bytes(
    data: bytes,
    mappings: MojangMappings,
    hierarchy: dict[str, list[str]],
) -> tuple[bytes, dict[str, int]]:
    """返回 `(新 class 字节, 计数)`。计数用于向调用方交代改了多少。"""
    pool = parse_constant_pool(data)
    lookup = _MemberLookup(mappings, hierarchy)

    entries: list[tuple[int, bytes] | None] = list(pool.entries)
    utf8_cache: dict[bytes, int] = {}
    nat_cache: dict[tuple[int, int], int] = {}
    for index in range(1, len(pool)):
        if pool.entries[index] is not None and pool.entries[index][0] == UTF8_TAG:
            utf8_cache.setdefault(pool.utf8(index), index)

    def add_utf8(value: bytes) -> int:
        existing = utf8_cache.get(value)
        if existing is not None:
            return existing
        if len(entries) >= 0xFFFF:
            raise InputError("常量池超出 65535 条，无法追加新名字")
        entries.append((UTF8_TAG, struct.pack(">H", len(value)) + value))
        utf8_cache[value] = len(entries) - 1
        return len(entries) - 1

    def add_name_and_type(name_index: int, desc_index: int) -> int:
        key = (name_index, desc_index)
        existing = nat_cache.get(key)
        if existing is not None:
            return existing
        if len(entries) >= 0xFFFF:
            raise InputError("常量池超出 65535 条，无法追加新名字")
        entries.append((NAME_AND_TYPE_TAG, struct.pack(">HH", name_index, desc_index)))
        nat_cache[key] = len(entries) - 1
        return len(entries) - 1

    stats = {"classes": 0, "members": 0}
    for index in range(1, len(pool)):
        entry = pool.entries[index]
        if entry is None:
            continue
        tag, raw = entry

        if tag == CLASS_TAG:
            name_index = struct.unpack_from(">H", raw, 0)[0]
            original = pool.utf8(name_index).decode("utf-8", "surrogateescape")
            replaced = remap_internal_name(original, mappings)
            if replaced != original:
                entries[index] = (CLASS_TAG, struct.pack(">H", add_utf8(replaced.encode("utf-8"))))
                stats["classes"] += 1
            continue

        if tag == 16:
            # MethodType 的 raw 直接是描述符 Utf8 下标。
            desc_index = struct.unpack_from(">H", raw, 0)[0]
            original_desc = pool.utf8(desc_index).decode("utf-8", "surrogateescape")
            new_desc = remap_descriptor(original_desc, mappings)
            if new_desc != original_desc:
                entries[index] = (tag, struct.pack(">H", add_utf8(new_desc.encode("utf-8"))))
                stats["members"] += 1
            continue

        if tag in (17, 18):
            # Dynamic / InvokeDynamic 的 raw 是 (bootstrap 方法下标, NameAndType 下标)。
            # 描述符里的类名（lambda 的返回类型常见）要跟着改，名字不动。
            nat_index = struct.unpack_from(">H", raw, 2)[0]
            nat = pool.raw(nat_index)
            name_index, desc_index = struct.unpack_from(">HH", nat, 0)
            original_desc = pool.utf8(desc_index).decode("utf-8", "surrogateescape")
            new_desc = remap_descriptor(original_desc, mappings)
            if new_desc != original_desc:
                entries[index] = (
                    tag,
                    struct.pack(">HH", struct.unpack_from(">H", raw, 0)[0],
                                add_name_and_type(name_index, add_utf8(new_desc.encode("utf-8")))),
                )
                stats["members"] += 1
            continue

        if tag not in _REF_TAGS:
            continue

        class_index, nat_index = struct.unpack_from(">HH", raw, 0)
        owner = pool.name_of(class_index)
        nat = pool.raw(nat_index)
        name_index, desc_index = struct.unpack_from(">HH", nat, 0)
        original_name = pool.utf8(name_index).decode("utf-8", "surrogateescape")
        original_desc = pool.utf8(desc_index).decode("utf-8", "surrogateescape")

        is_method = tag != FIELDREF_TAG
        new_name = lookup.find(owner, original_name, original_desc, is_method)
        new_desc = remap_descriptor(original_desc, mappings)
        if new_name == original_name and new_desc == original_desc:
            continue
        entries[index] = (
            tag,
            struct.pack(
                ">HH",
                class_index,
                add_name_and_type(
                    add_utf8(new_name.encode("utf-8")),
                    add_utf8(new_desc.encode("utf-8")),
                ),
            ),
        )
        stats["members"] += 1

    if len(entries) > 0xFFFF:
        raise InputError("常量池超出 65535 条")

    parts = _partition(data, pool)
    owner = pool.name_of(struct.unpack_from(">H", data, pool.end_offset + 2)[0])

    def member_bytes(member: _Member, is_method: bool) -> bytes:
        name = pool.utf8(member.name_index).decode("utf-8", "surrogateescape")
        desc = pool.utf8(member.desc_index).decode("utf-8", "surrogateescape")
        new_name = lookup.find(owner, name, desc, is_method)
        new_desc = remap_descriptor(desc, mappings)
        attributes = attribute_bytes(member.start + 6, member.end)
        if new_name == name and new_desc == desc and attributes is None:
            return data[member.start : member.end]
        stats["members"] += 1
        return (
            data[member.start : member.start + 2]
            + struct.pack(
                ">HH",
                add_utf8(new_name.encode("utf-8")),
                add_utf8(new_desc.encode("utf-8")),
            )
            + (attributes if attributes is not None else data[member.start + 6 : member.end])
        )

    def attribute_bytes(blob_start: int, blob_end: int) -> bytes | None:
        """重写 `Signature` 与 `InnerClasses`；无需改动时返回 None。

        - `Signature` 是编译期的唯一类型来源：泛型字段（`Registry<Block>`、
          泛型交易表）不换它，javac 会按签名去找混淆类。
        - `InnerClasses` 的简单名要换成 mojmap 名，否则嵌套类型解析不到。
        """
        changed = False
        count = struct.unpack_from(">H", data, blob_start)[0]
        out = bytearray(data[blob_start : blob_start + 2])
        cursor = blob_start + 2
        for _ in range(count):
            name_index = struct.unpack_from(">H", data, cursor)[0]
            length = struct.unpack_from(">I", data, cursor + 2)[0]
            body = cursor + 6
            end = body + length
            name = pool.utf8(name_index).decode("utf-8", "surrogateescape")
            if name == "Signature" and length == 2:
                signature_index = struct.unpack_from(">H", data, body)[0]
                text = pool.utf8(signature_index).decode("utf-8", "surrogateescape")
                replaced = remap_signature(text, mappings)
                if replaced != text:
                    changed = True
                    out += data[cursor:body] + struct.pack(">H", add_utf8(replaced.encode("utf-8")))
                else:
                    out += data[cursor:end]
            elif name == "InnerClasses":
                inner_count = struct.unpack_from(">H", data, body)[0]
                chunk = bytearray(data[cursor : body + 2])
                position = body + 2
                for _ in range(inner_count):
                    inner, outer, inner_name, flags = struct.unpack_from(">HHHH", data, position)
                    if inner and inner_name:
                        simple = pool.utf8(inner_name).decode("utf-8", "surrogateescape")
                        mapped = mappings.class_name(pool.name_of(inner))
                        new_simple = mapped.rsplit("$", 1)[-1]
                        if new_simple != simple:
                            changed = True
                            inner_name = add_utf8(new_simple.encode("utf-8"))
                    chunk += struct.pack(">HHHH", inner, outer, inner_name, flags)
                    position += 8
                out += chunk
            else:
                out += data[cursor:end]
            cursor = end
        return bytes(out) if changed else None

    # 先算成员字节：这一步会往常量池追加 Utf8 / NameAndType，
    # 必须在写 constant_pool_count 之前完成，否则新条目的下标越界。
    field_bytes = [member_bytes(member, is_method=False) for member in parts["fields"]]
    method_bytes = [member_bytes(member, is_method=True) for member in parts["methods"]]
    class_attributes = attribute_bytes(
        parts["attributes_start"],
        parts["attributes_start"] + 2 + sum(end - start for _, start, end in parts["attributes"]),
    )

    out = bytearray(data[:8])
    out += struct.pack(">H", len(entries))
    for entry in entries[1:]:
        if entry is None:
            continue
        out += bytes([entry[0]]) + entry[1]
    out += parts["head"]
    for chunk in field_bytes:
        out += chunk
    out += parts["between"]
    for chunk in method_bytes:
        out += chunk
    if class_attributes is not None:
        out += class_attributes
    else:
        out += data[parts["attributes_start"] : parts["attributes_start"] + 2]
        for _, start, end in parts["attributes"]:
            out += data[start:end]
    out += parts["tail"]
    return bytes(out), stats


def _entry_class_name(entry_name: str) -> str | None:
    """条目名 → 类 internal 名；非 class 返回 None。"""
    if not entry_name.endswith(".class"):
        return None
    match = _VERSION_PREFIX.match(entry_name)
    stem = match.group(1) if match else entry_name
    return stem[: -len(".class")]


def scan_hierarchy(jar: Path) -> dict[str, list[str]]:
    """先扫一遍 jar 建继承关系，供成员查表使用。"""
    hierarchy: dict[str, list[str]] = {}
    with zipfile.ZipFile(jar) as archive:
        for info in archive.infolist():
            name = _entry_class_name(info.filename)
            if name is None or info.is_dir():
                continue
            data = archive.read(info)
            pool = parse_constant_pool(data)
            hierarchy.update(hierarchy_of(data, pool))
    return hierarchy


def remap_jar(
    source: Path,
    dest: Path,
    mappings: MojangMappings,
    *,
    required_classes: tuple[str, ...] = (),
) -> dict[str, int]:
    """重映射整份 jar。产物是可直接 `-cp` 启动的普通 jar。"""
    if not source.is_file():
        raise InputError(f"待重映射的 jar 不存在：{source}")
    hierarchy = scan_hierarchy(source)
    totals = {"class_files": 0, "renamed_classes": 0, "renamed_members": 0, "other_files": 0}

    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(dest, "w") as out:
        for info in src.infolist():
            if info.is_dir():
                continue
            data = src.read(info)
            original = _entry_class_name(info.filename)
            if original is None:
                out.writestr(info.filename, data)
                totals["other_files"] += 1
                continue
            replaced = mappings.class_name(original)
            mapped, stats = remap_class_bytes(data, mappings, hierarchy)
            prefix_length = len(info.filename) - len(original) - len(".class")
            out.writestr(info.filename[:prefix_length] + replaced + ".class", mapped)
            totals["class_files"] += 1
            totals["renamed_classes"] += 1 if replaced != original else 0
            totals["renamed_members"] += stats["members"]

    with zipfile.ZipFile(dest) as archive:
        present = {_entry_class_name(name) for name in archive.namelist()}
    missing = [name for name in required_classes if name not in present]
    if missing:
        raise InputError(
            "重映射结果缺关键类（映射与 jar 版本可能不匹配）：" + ", ".join(missing)
        )
    return totals
