# 运行期取值

服务端 jar 是混淆名，反编译源码是 mojmap 名。`ra dump` 把 jar 按 Mojang 官方映射改名，跑一个只读取值的主类。产物有两个用途：1.18.2 的交易事实直接由它产生；方块属性与它逐项对账。

## 命令

```bash
ra dump --label <label>                    # 取值，写缓存
ra dump --label <label> --diff             # 取值并与 output/<label>/facts/ 对账
ra dump --label <label> --force            # 忽略缓存重跑
ra dump --label <label> --mappings <文件>  # 离线：指定本地 server_mappings（仅需要改名的版本）
```

当前只有 1.18.2 有 dump 主类（`dump.Dump1182`，源码在仓库根 `java/dump/`）。其它版本的方块硬度族与交易已能从默认组件报告与数据包取得，不走这条路。

需要 JDK（含 `javac`），与 datagen 共用 `inputs/manifest.toml` 里的 `java_home`。

## 步骤

1. 解 bundler，取内层 server jar 与 libraries。
2. 从 Mojang 版本清单取该版本的 `downloads.server_mappings`，按 SHA1 校验后放 `.cache/mappings/<sha1>/server.txt`。
3. 需要改名的版本用映射改写内层 jar 的类名与成员名；26.3 的内层 jar 已是 mojmap 名，直接跳过。
4. 编译该版本登记的主类（`java/dump/`），在「classes + jar（改写后或原样）+ libraries」classpath 下运行。
5. 写 `out/blocks.json` 与 `out/trades.json`，做完整性检查后写 marker。

缓存目录按「jar 摘要 + Java 大版本 + 映射 SHA1 + 主类名与其源码摘要」命名。命中判定读已有 marker，比对 jar 摘要、Java 版本与主类源码摘要：映射 SHA1 要联网取版本清单才知道，判定不能依赖它，否则离线时即使产物已在也跑不起来。任一项变化都重新取值。

## 产物

| 路径 | 内容 |
|---|---|
| `.cache/server-dump-<key>/out/blocks.json` | 方块 id → `hardness` / `explosion_resistance` / `requires_correct_tool` |
| `.cache/server-dump-<key>/out/trades.json` | 职业 → 等级 → 交易条目（所得物品、支付物品与数量、`max_uses` / `xp` / `price_multiplier`、形态类名） |
| `.cache/server-dump-<key>/.dump.json` | 缓存键与 provenance：jar 摘要、映射 SHA1、主类源码摘要、改名统计、产物摘要 |
| `.cache/server-dump-<key>/dump.log` | 编译与运行日志 |
| `output/<label>/report/dump_diff.json` | `--diff` 的对账结果 |

映射文件头写明不得重分发，因此只落在 `.cache/` 或输入包内，不进版本库、不随产物分发。jar 改名结果同样只进 `.cache/`。

## 取值口径

- 方块硬度与爆炸抗性取 `Block.defaultDestroyTime()` 与 `Block.getExplosionResistance()`。
- `requires_correct_tool` 取 `BlockStateBase.requiresCorrectToolForDrops()`，经 `Block.defaultBlockState()` 调用；`BlockBehaviour` 本身没有这个方法。
- 交易取 `VillagerTrades.TRADES` 与 `WANDERING_TRADER_TRADES`，条目调用 `ItemListing.getOffer(null, Random)`。
- 两类条目需要实体才能出价，传 `null` 取不到，改为读字段：
  - 村民类型支付：按类型映射展开成多条，每条对应一种支付物。
  - 藏宝图：支付物是绿宝石与指南针，所得为 `filled_map`。
- 价格在 `getOffer` 里按附魔等级上浮的形态（`EnchantedItemForEmeralds` / `EnchantBookForEmeralds`），运行期值只是构造参数的一个随机实例。

## 作为事实来源

1.18.2 与 26.3 的方块属性、以及 1.18.2 的交易，都由取值产物直接产生。`ra ingest` 与 `ra run` 在存在主类的版本上会自动跑取值；26.3 的交易来自数据包，不经过这条路。

- 事实形状：方块是 `mining` 事实的 `form = block`；交易是 `code_link` 的 `yield` 链接。两者 `prov.input = dump`。
- 台账各记一行 `dump/<label>/blocks.json` 与 `dump/<label>/trades.json`，说明产物产出了多少条。
- 方块覆盖面与 `registry` 事实逐条比对，缺项或多项都报错；产物缺失或编译失败也直接报错，不回退到源码解析。
- 附魔书的价格是随机实例，`meta.price_random` 标明；其余数量是构造参数，`writable_book` 这类受堆叠上限约束的实际值也是运行期结果。

前置条件因此从「有 jar」变成「有 jar 与 JDK」；26.3 的内层 jar 已是 mojmap 名，不需要映射与改名，1.18.2 首次取值需要取一次官方映射。

## 对账口径

对账只读 `output/<label>/facts/`，不改事实。两族与事实均已同源，`--diff` 用于发现事实层转换错误；两版当前应零差异。两边都摊成可比较的键：

- 方块：`id → (hardness, explosion_resistance, requires_correct_tool)`
- 交易：`(职业, 等级, 形态, 所得物品, 所得数量, 支付物品)`，数量单列比较

交易差异分四类，只有前三类需要看。迁移后交易应零差异，不为零说明事实层转换有误：

| 类别 | 含义 |
|---|---|
| 仅 dump / 仅源码 | 一边有、一边没有的键，通常是源码解析漏项或字段取错 |
| 数量差异 | 非附魔类交易的数量不一致 |
| 随机价格差异 | 附魔类交易的数量不一致，运行期值含随机上浮，属可解释差异 |
| 字段差异 | 方块某一字段的值不一致 |

## 边界

- 只改名，不改方法体：产出仍是「服务端 jar 的行为」。
- 结构拼装器里的实体与模板绑定不在注册表里，取值要真跑世界生成，这条路不覆盖。
- 取值给结果不给归因：它能证明「真值是什么」，说不清「源码为什么错」。
- 只有交易已接成事实来源；方块属性进入事实需要 26.3 的主类与同等对账。
