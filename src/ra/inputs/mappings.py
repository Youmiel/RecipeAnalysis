"""Mojang 官方混淆映射：获取、校验、解析成改名表。

jar 内层是混淆名，反编译源码是 mojmap 名。运行期 dump 程序按 mojmap 名编译，
因此必须先把内层 jar 换名。换名依据只有一份事实源：Mojang 随版本发布的
`server_mappings`。

映射文件头写明不得重分发，因此它不进版本库，与 `server.jar` 同级放在
`.cache/` 或输入包里；按 SHA1 校验后才使用。

proguard 文本的形状：

```
net.minecraft.server.Bootstrap -> yv:
    void bootStrap() -> a
    net.minecraft.world.level.block.state.BlockState getBlockState(...) -> a
    boolean requiresCorrectToolForDrops -> f
```

类行不缩进且以 `:` 结尾；成员行缩进。成员行可能带 `1:1:` 行号前缀，
必须剥掉，否则类型会解析成一串数字。成员行左侧是 mojmap 签名，右侧是混淆名。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..errors import InputError
from ..util.hashing import sha1_file

VERSION_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
MAPPINGS_NAME = "server.txt"
CACHE_DIRNAME = "mappings"
PROVENANCE_NAME = "source.json"

PRIMITIVES = {
    "void": "V",
    "boolean": "Z",
    "byte": "B",
    "char": "C",
    "short": "S",
    "int": "I",
    "long": "J",
    "float": "F",
    "double": "D",
}


@dataclass(frozen=True)
class MappingsSource:
    """一份已校验的映射文件。`sha1` 与 `version` 进 provenance。"""

    path: Path
    sha1: str
    version: str
    url: str
    cache_hit: bool

    def as_json(self) -> dict:
        return {
            "path": str(self.path),
            "sha1": self.sha1,
            "version": self.version,
            "url": self.url,
            "cache_hit": self.cache_hit,
        }


@dataclass(frozen=True)
class MojangMappings:
    """改名表。

    - `classes`：混淆 internal 名 → mojmap internal 名
    - `fields` / `methods`：`(混淆 owner, 混淆成员名, 混淆描述符)` → mojmap 名

    成员映射只落在**定义类**上。子类调用父类方法时，查表要沿继承链走，
    这一步在 `remap` 模块做（需要 jar 里的继承关系）。
    """

    version: str
    sha1: str
    classes: dict[str, str]
    fields: dict[tuple[str, str, str], str]
    methods: dict[tuple[str, str, str], str]

    def class_name(self, obf_internal: str) -> str:
        return self.classes.get(obf_internal, obf_internal)


def _fetch_json(url: str, timeout: int) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "recipe-analysis/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise InputError(f"无法获取 {url}：{exc}") from exc
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{url} 不是合法 JSON：{exc}") from exc


def _download(url: str, dest: Path, timeout: int) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "recipe-analysis/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            dest.write_bytes(response.read())
    except (urllib.error.URLError, OSError) as exc:
        raise InputError(f"无法下载 {url}：{exc}") from exc


def _locate_server_mappings(version: str, timeout: int) -> tuple[str, str]:
    """返回 `(url, sha1)`。找不到该版本时说明可用 `--mappings` 指定本地文件。"""
    manifest = _fetch_json(VERSION_MANIFEST_URL, timeout)
    versions = manifest.get("versions")
    if not isinstance(versions, list):
        raise InputError(f"{VERSION_MANIFEST_URL} 缺少 versions 列表")
    entry = next((item for item in versions if item.get("id") == version), None)
    if entry is None:
        raise InputError(
            f"官方版本清单里没有 {version}。快照或未发布版本没有 server_mappings，"
            "请用 --mappings 指定本地映射文件"
        )
    meta = _fetch_json(entry["url"], timeout)
    downloads = meta.get("downloads")
    mapping = downloads.get("server_mappings") if isinstance(downloads, dict) else None
    if not isinstance(mapping, dict) or not mapping.get("url"):
        raise InputError(f"{version} 的版本元数据里没有 downloads.server_mappings")
    return str(mapping["url"]), str(mapping.get("sha1") or "")


def ensure_mappings(
    version: str,
    cache_root: Path,
    *,
    local: Path | None = None,
    timeout: int = 60,
    force: bool = False,
) -> MappingsSource:
    """取得某个版本的官方映射。`local` 给出时只校验、不下载。"""
    if local is not None:
        if not local.is_file():
            raise InputError(f"映射文件不存在：{local}")
        sha1 = sha1_file(local)
        provenance = local.parent / PROVENANCE_NAME
        url = ""
        if provenance.is_file():
            try:
                recorded = json.loads(provenance.read_text(encoding="utf-8"))
                url = str(recorded.get("url") or "")
            except (OSError, json.JSONDecodeError):
                url = ""
        return MappingsSource(
            path=local,
            sha1=sha1,
            version=version,
            url=url,
            cache_hit=True,
        )

    url, expected = _locate_server_mappings(version, timeout)
    if not expected:
        raise InputError(f"{version} 的 server_mappings 没有提供 SHA1，无法校验")

    cache_dir = cache_root / CACHE_DIRNAME / expected
    target = cache_dir / MAPPINGS_NAME
    provenance = cache_dir / PROVENANCE_NAME

    if not force and target.is_file() and sha1_file(target) == expected:
        return MappingsSource(
            path=target,
            sha1=expected,
            version=version,
            url=url,
            cache_hit=True,
        )

    cache_dir.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    _download(url, target, timeout)
    actual = sha1_file(target)
    if actual != expected:
        target.unlink(missing_ok=True)
        raise InputError(
            f"映射文件 SHA1 不符：期望 {expected}，实际 {actual}（已删除下载文件）"
        )
    provenance.write_text(
        json.dumps(
            {"version": version, "url": url, "sha1": expected},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return MappingsSource(
        path=target,
        sha1=expected,
        version=version,
        url=url,
        cache_hit=False,
    )


def _strip_line_prefix(text: str) -> str:
    """去掉 `1:1:` 这类行号前缀。"""
    head, _, rest = text.partition(":")
    if head.isdigit():
        second, _, tail = rest.partition(":")
        if second.isdigit():
            return tail.strip()
    return text


def _type_desc(name: str, mojmap_to_obf: dict[str, str]) -> str:
    if name.endswith("[]"):
        return "[" + _type_desc(name[:-2], mojmap_to_obf)
    if name in PRIMITIVES:
        return PRIMITIVES[name]
    obf = mojmap_to_obf.get(name)
    if obf is None:
        return "L" + name.replace(".", "/") + ";"
    return "L" + obf + ";"


def _method_desc(left: str, mojmap_to_obf: dict[str, str]) -> str | None:
    """`<ret> <name>(<args>)` → 混淆描述符；形状不符返回 None。"""
    signature = left
    open_paren = signature.find("(")
    if open_paren < 0:
        return None
    name_part = signature[:open_paren].rstrip()
    if " " not in name_part:
        return None
    ret_type, _ = name_part.rsplit(" ", 1)
    args_text = signature[open_paren + 1 :].rstrip()
    if not args_text.endswith(")"):
        return None
    args_text = args_text[:-1].strip()
    args = [item.strip() for item in args_text.split(",")] if args_text else []
    desc = "(" + "".join(_type_desc(item, mojmap_to_obf) for item in args) + ")"
    desc += _type_desc(ret_type.strip(), mojmap_to_obf)
    return desc


def parse_proguard(text: str, *, version: str = "", sha1: str = "") -> MojangMappings:
    """解析 proguard 文本。形状不符直接报错，不静默跳过。"""
    mojmap_to_obf: dict[str, str] = {}
    classes: dict[str, str] = {}
    raw_members: list[tuple[str, str, str, bool]] = []

    current: str | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith((" ", "\t")):
            line = raw.strip()
            if not line.endswith(":"):
                raise InputError(f"映射第 {number} 行：类行不以冒号结尾：{line!r}")
            left, _, right = line[:-1].partition(" -> ")
            if not right:
                raise InputError(f"映射第 {number} 行：类行缺 `->`：{line!r}")
            obf = right.strip().replace(".", "/")
            mojmap = left.strip().replace(".", "/")
            classes[obf] = mojmap
            mojmap_to_obf[left.strip()] = obf
            current = obf
            continue

        if current is None:
            raise InputError(f"映射第 {number} 行：成员行出现在任何类行之前")
        line = raw.strip()
        if " -> " not in line:
            raise InputError(f"映射第 {number} 行：成员行缺 `->`：{line!r}")
        left, _, obf_name = line.rpartition(" -> ")
        left = _strip_line_prefix(left.strip())
        obf_name = obf_name.strip()
        is_method = "(" in left
        raw_members.append((current, left, obf_name, is_method))

    fields: dict[tuple[str, str, str], str] = {}
    methods: dict[tuple[str, str, str], str] = {}
    for owner, left, obf_name, is_method in raw_members:
        if is_method:
            desc = _method_desc(left, mojmap_to_obf)
            if desc is None:
                raise InputError(f"映射方法行形状不符：{left!r}")
            name_part = left[: left.find("(")].rstrip()
            mojmap_name = name_part.rsplit(" ", 1)[-1]
            methods[(owner, obf_name, desc)] = mojmap_name
            continue
        if " " not in left:
            raise InputError(f"映射字段行形状不符：{left!r}")
        type_name, mojmap_name = left.rsplit(" ", 1)
        fields[(owner, obf_name, _type_desc(type_name.strip(), mojmap_to_obf))] = mojmap_name

    if not classes:
        raise InputError("映射文件里没有任何类映射，形状不对")
    return MojangMappings(
        version=version,
        sha1=sha1,
        classes=classes,
        fields=fields,
        methods=methods,
    )


def load_mappings(source: MappingsSource) -> MojangMappings:
    try:
        text = source.path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise InputError(f"读取映射失败：{source.path}：{exc}") from exc
    return parse_proguard(text, version=source.version, sha1=source.sha1)
