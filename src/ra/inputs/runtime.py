"""运行期 dump：把服务端 jar 重映射成 mojmap 名，跑一个只读的 Java 主类取值。

与 `datagen.py` 同构：解 bundler → 组 classpath → 用 `manifest.toml` 指定的
Java 跑一个主类 → 产物落缓存。差别只有两处：先按官方映射改名，主类是本项目
自己的 dump 程序。

缓存键 = jar 摘要 + Java 大版本 + 映射 SHA1 + dump 程序名与其源码摘要。
源码改了键就变，不会复用旧值。产物只落 `.cache/`，不进版本库。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..errors import InputError
from ..paths import pack_jar, pack_version_json
from ..util.hashing import sha256_file
from ..util.jsonio import write_json
from .jar import JarInfo, classpath, extract_bundler, inspect_jar
from .java import JavaRuntime, resolve_java
from .manifest import Manifest
from .mappings import MappingsSource, ensure_mappings, load_mappings
from .remap import remap_jar

CACHE_MARKER = ".dump.json"
DUMP_LOG = "dump.log"
REMAPPED_JAR = "server-mojmap.jar"
CLASSES_DIR = "classes"
OUT_DIR = "out"

@dataclass(frozen=True)
class Program:
    """一个版本的取值主类。

    `needs_remap` 区分两种 jar：1.18.2 的内层 jar 是混淆名，要先按官方映射改名；
    26.3 的内层 jar 直接是 mojmap 名，不需要映射与改名。产物清单按版本不同。
    """

    main_class: str
    source: str
    required_classes: tuple[str, ...]
    outputs: tuple[str, ...]
    needs_remap: bool = True


# Java 源码与 Python 包只有「编译命令 + JSON 产物」这一层约定：主类独立编译、
# 读写约定好的文件。因此它不进 `src/ra/`，只在仓库根 `java/` 下按包目录摆放。
PROGRAMS: dict[str, Program] = {
    "1.18.2": Program(
        main_class="dump.Dump1182",
        source="java/dump/Dump1182.java",
        required_classes=(
            "net/minecraft/server/Bootstrap",
            "net/minecraft/world/level/block/Block",
            "net/minecraft/world/entity/npc/VillagerTrades",
        ),
        outputs=("blocks.json", "trades.json"),
    ),
    "26.3": Program(
        main_class="dump.Dump263",
        source="java/dump/Dump263.java",
        required_classes=(
            "net/minecraft/server/Bootstrap",
            "net/minecraft/world/level/block/Block",
        ),
        outputs=("blocks.json",),
        needs_remap=False,
    ),
}


@dataclass(frozen=True)
class DumpResult:
    root: Path
    cache_hit: bool
    jar_digest: str
    java: JavaRuntime
    mappings: MappingsSource | None
    program: str
    program_sha256: str
    remap: dict[str, int]
    outputs: tuple[str, ...]
    log_path: Path

    def as_json(self) -> dict:
        return {
            "root": str(self.root),
            "cache_hit": self.cache_hit,
            "jar_sha256": self.jar_digest,
            "java": self.java.as_json(),
            "mappings": self.mappings.as_json() if self.mappings is not None else None,
            "program": self.program,
            "program_sha256": self.program_sha256,
            "remap": dict(self.remap),
            "log": str(self.log_path),
            "outputs": {
                name: sha256_file(self.root / name)
                for name in self.outputs
                if (self.root / name).is_file()
            },
        }


def program_available(label: str) -> bool:
    """该版本是否有运行期取值主类。没有则这类事实仍由源码侧提供。"""
    return label in PROGRAMS


def program_for(label: str) -> Program:
    program = PROGRAMS.get(label)
    if program is None:
        raise InputError(
            f"{label} 没有运行期 dump 程序。已支持：{', '.join(sorted(PROGRAMS))}。"
            "高版本的组件与数据包导出已覆盖同类事实，不需要这条路"
        )
    return program


def cache_key(
    jar_digest: str,
    java_major: int,
    mappings_sha1: str,
    program: str,
    program_sha256: str,
) -> str:
    payload = json.dumps(
        {
            "jar": jar_digest,
            "java": java_major,
            "mappings": mappings_sha1,
            "program": program,
            "program_sha256": program_sha256,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_outputs(root: Path, outputs: tuple[str, ...]) -> list[str]:
    missing = [name for name in outputs if not (root / name).is_file()]
    if missing:
        raise InputError(f"dump 产物不完整，缺 {', '.join(missing)}：{root}")
    for name in outputs:
        try:
            doc = json.loads((root / name).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InputError(f"dump 产物 {name} 无法解析：{exc}") from exc
        if not isinstance(doc, dict) or not doc:
            raise InputError(f"dump 产物 {name} 为空对象")
    return []


def _javac_for(java: JavaRuntime) -> Path:
    name = "javac.exe" if java.path.suffix.lower() == ".exe" else "javac"
    candidate = java.path.with_name(name)
    if not candidate.is_file():
        raise InputError(
            f"{java.path} 同目录没有 {name}。运行期 dump 需要 JDK（含 javac），"
            "请在 manifest.toml 的 java_home 指向 JDK"
        )
    return candidate


def _tail(path: Path, lines: int = 20) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(text[-lines:])


def _inner_jar(info: JarInfo, work: Path) -> Path:
    if not info.versions:
        raise InputError("jar 里没有 versions 清单，无法定位服务端内层 jar")
    return work / "META-INF" / "versions" / info.versions[0].path


def _version_id(manifest: Manifest) -> str:
    """官方映射按版本 id 取。`version.json` 是 jar 里的原始事实，缺了就用目录名。"""
    path = pack_version_json(manifest.pack_dir)
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            doc = {}
        value = doc.get("id") if isinstance(doc, dict) else None
        if isinstance(value, str) and value:
            return value
    return manifest.label


def _cached_result(
    cache_root: Path,
    jar_digest: str,
    java_version: int,
    main_class: str,
    program_sha256: str,
    outputs: tuple[str, ...],
) -> DumpResult | None:
    """先按「jar + Java + 主类源码」找已完成的取值。

    缓存目录名含映射 SHA1，而取 SHA1 要先联网请求版本清单。离线时那份清单
    也拿不到，所以命中判定不能依赖目录名：读已有 marker 比对即可。
    """
    for marker in cache_root.glob("server-dump-*/.dump.json"):
        try:
            recorded = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if recorded.get("jar_sha256") != jar_digest:
            continue
        if recorded.get("program") != main_class:
            continue
        if recorded.get("program_sha256") != program_sha256:
            continue
        if (recorded.get("java") or {}).get("version") != java_version:
            continue
        out_dir = marker.parent / OUT_DIR
        if not all((out_dir / name).is_file() for name in outputs):
            continue
        recorded_mappings = recorded.get("mappings")
        mappings = None
        if isinstance(recorded_mappings, dict) and recorded_mappings.get("sha1"):
            mappings = MappingsSource(
                path=Path(recorded_mappings.get("path", "")),
                sha1=recorded_mappings.get("sha1", ""),
                version=recorded_mappings.get("version", ""),
                url=recorded_mappings.get("url", ""),
                cache_hit=True,
            )
        return DumpResult(
            root=out_dir,
            cache_hit=True,
            jar_digest=jar_digest,
            java=JavaRuntime(
                path=Path((recorded.get("java") or {}).get("path", "")),
                version=java_version,
                component=(recorded.get("java") or {}).get("component", ""),
            ),
            mappings=mappings,
            program=main_class,
            program_sha256=program_sha256,
            remap=dict(
                recorded.get("remap")
                or {
                    "class_files": 0,
                    "renamed_classes": 0,
                    "renamed_members": 0,
                    "other_files": 0,
                }
            ),
            outputs=outputs,
            log_path=marker.parent / DUMP_LOG,
        )
    return None


def ensure_dump(
    manifest: Manifest,
    cache_root: Path,
    *,
    force: bool = False,
    mappings_local: Path | None = None,
) -> DumpResult:
    program = program_for(manifest.label)
    main_class = program.main_class
    source = cache_root.parent / program.source
    if not source.is_file():
        raise InputError(
            f"dump 源码缺失：{source}\n"
            "`ra dump` 需要仓库内的 `java/` 源码树；从 wheel 安装时不包含它"
        )
    program_sha256 = sha256_file(source)

    jar_path = pack_jar(manifest.pack_dir)
    info = inspect_jar(jar_path)
    jar_digest = sha256_file(jar_path)
    java = resolve_java(
        manifest.resolve(manifest.java_home),
        info.java_version,
        info.java_component,
        manifest.label,
    )

    if not force:
        cached = _cached_result(
            cache_root, jar_digest, java.version, main_class, program_sha256, program.outputs
        )
        if cached is not None:
            return cached

    mappings = None
    if program.needs_remap:
        mappings = ensure_mappings(
            _version_id(manifest),
            cache_root,
            local=mappings_local,
            force=force,
        )
    mappings_sha1 = mappings.sha1 if mappings is not None else "none"

    key = cache_key(jar_digest, java.version, mappings_sha1, main_class, program_sha256)
    cache_dir = cache_root / f"{jar_path.stem}-dump-{key[:12]}"
    marker = cache_dir / CACHE_MARKER
    log_path = cache_dir / DUMP_LOG

    if not force and marker.is_file():
        try:
            recorded = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            recorded = {}
        if recorded.get("key") == key:
            _validate_outputs(cache_dir / OUT_DIR, program.outputs)
            return DumpResult(
                root=cache_dir / OUT_DIR,
                cache_hit=True,
                jar_digest=jar_digest,
                java=java,
                mappings=mappings,
                program=main_class,
                program_sha256=program_sha256,
                remap=dict(
                    recorded.get("remap")
                    or {
                        "class_files": 0,
                        "renamed_classes": 0,
                        "renamed_members": 0,
                        "other_files": 0,
                    }
                ),
                outputs=program.outputs,
                log_path=log_path,
            )

    if force and cache_dir.exists():
        shutil.rmtree(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    work = cache_dir / "bundler"
    print(f"解出 bundler 制品 → {work}", file=sys.stderr)
    extract_bundler(info, work)
    cp = classpath(info, work)
    inner = _inner_jar(info, work)
    libraries = [entry for entry in cp if Path(entry) != inner]

    remapped = cache_dir / REMAPPED_JAR
    if program.needs_remap:
        assert mappings is not None
        print(f"按官方映射改名（{mappings.version}，sha1 {mappings.sha1[:12]}…）", file=sys.stderr)
        stats = remap_jar(
            inner,
            remapped,
            load_mappings(mappings),
            required_classes=program.required_classes,
        )
    else:
        # 26.3 这类版本的内层 jar 直接就是 mojmap 名，不需要映射与改名。
        print(f"内层 jar 已是 mojmap 名，跳过改名：{inner.name}", file=sys.stderr)
        remapped = inner
        stats = {"class_files": 0, "renamed_classes": 0, "renamed_members": 0, "other_files": 0}

    classes = cache_dir / CLASSES_DIR
    classes.mkdir(parents=True, exist_ok=True)
    javac = _javac_for(java)
    compile_cmd = [
        str(javac),
        "-encoding",
        "UTF-8",
        "-nowarn",
        "-proc:none",
        "-d",
        str(classes),
        "-cp",
        os.pathsep.join([str(remapped), *libraries]),
        str(source),
    ]
    print(f"编译 dump 程序（{javac.name} {java.version}）", file=sys.stderr)
    with log_path.open("w", encoding="utf-8", newline="\n") as log:
        proc = subprocess.run(
            compile_cmd, cwd=str(cache_dir), stdout=log, stderr=subprocess.STDOUT
        )
        if proc.returncode != 0:
            raise InputError(
                f"dump 程序编译失败（exit {proc.returncode}），日志：{log_path}\n"
                f"最后几行：\n{_tail(log_path)}"
            )

        out_dir = cache_dir / OUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        run_cmd = [
            str(java.path),
            "-cp",
            os.pathsep.join([str(classes), str(remapped), *libraries]),
            main_class,
            str(out_dir),
        ]
        print(f"运行 dump 程序：{main_class}", file=sys.stderr)
        proc = subprocess.run(
            run_cmd,
            cwd=str(cache_dir),
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=900,
        )
        if proc.returncode != 0:
            raise InputError(
                f"dump 程序失败（exit {proc.returncode}），日志：{log_path}\n"
                f"最后几行：\n{_tail(log_path)}"
            )

    notes = _validate_outputs(out_dir, program.outputs)
    write_json(
        marker,
        {
            "key": key,
            "jar_sha256": jar_digest,
            "java": java.as_json(),
            "mappings": mappings.as_json() if mappings is not None else None,
            "program": main_class,
            "program_sha256": program_sha256,
            "remap": stats,
            "notes": notes,
        },
    )
    return DumpResult(
        root=out_dir,
        cache_hit=False,
        jar_digest=jar_digest,
        java=java,
        mappings=mappings,
        program=main_class,
        program_sha256=program_sha256,
        remap=stats,
        outputs=program.outputs,
        log_path=log_path,
    )
