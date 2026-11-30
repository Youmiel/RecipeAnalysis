package dump;

import it.unimi.dsi.fastutil.ints.Int2ObjectMap;
import net.minecraft.SharedConstants;
import net.minecraft.core.Registry;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.entity.npc.VillagerProfession;
import net.minecraft.world.entity.npc.VillagerTrades;
import net.minecraft.world.entity.npc.VillagerTrades.ItemListing;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.trading.MerchantOffer;
import net.minecraft.world.level.block.Block;

import java.io.IOException;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;

/**
 * 1.18.2 运行期取值：方块硬度族与村民交易表。
 *
 * 只用公开 API：注册表是静态初始化，{@link Bootstrap#bootStrap()} 不启动服务端、
 * 不读世界。交易表里有两类 {@code getOffer} 需要实体（村民类型支付、藏宝图），
 * 传 null 取不到，改为直接读字段——字段名与 {@code inputs/<label>/java} 的
 * 反编译源码一致（jar 已按官方映射改成 mojmap 名）。
 */
public final class Dump1182 {

    private static final Random RANDOM = new Random(0L);

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("用法: ra.dump.Dump1182 <输出目录>");
            System.exit(2);
        }
        Path out = Path.of(args[0]);
        Files.createDirectories(out);

        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();

        dumpBlocks(out.resolve("blocks.json"));
        dumpTrades(out.resolve("trades.json"));
        System.err.println("dump 完成: " + out);
    }

    private static void dumpBlocks(Path path) throws IOException {
        Registry<Block> registry = Registry.BLOCK;
        Map<String, BlockData> rows = new LinkedHashMap<>();
        for (Block block : registry) {
            ResourceLocation id = registry.getKey(block);
            if (id == null) {
                continue;
            }
            rows.put(id.toString(), new BlockData(
                    block.defaultDestroyTime(),
                    block.getExplosionResistance(),
                    block.defaultBlockState().requiresCorrectToolForDrops()));
        }

        StringBuilder json = new StringBuilder();
        json.append("{\n");
        List<String> ids = new ArrayList<>(rows.keySet());
        ids.sort(Comparator.naturalOrder());
        for (int i = 0; i < ids.size(); i++) {
            String id = ids.get(i);
            BlockData data = rows.get(id);
            json.append("  \"").append(escape(id)).append("\": {");
            json.append("\"hardness\": ").append(floatText(data.hardness)).append(", ");
            json.append("\"explosion_resistance\": ").append(floatText(data.resistance)).append(", ");
            json.append("\"requires_correct_tool\": ").append(data.requiresTool);
            json.append("}");
            json.append(i + 1 < ids.size() ? ",\n" : "\n");
        }
        json.append("}\n");
        Files.writeString(path, json.toString(), StandardCharsets.UTF_8);
    }

    private static void dumpTrades(Path path) throws IOException {
        Map<String, Map<Integer, List<Offer>>> professions = new LinkedHashMap<>();

        for (Map.Entry<VillagerProfession, Int2ObjectMap<ItemListing[]>> entry
                : VillagerTrades.TRADES.entrySet()) {
            String profession = Registry.VILLAGER_PROFESSION.getKey(entry.getKey()).toString();
            Map<Integer, List<Offer>> levels =
                    professions.computeIfAbsent(profession, key -> new LinkedHashMap<>());
            for (Int2ObjectMap.Entry<ItemListing[]> level : entry.getValue().int2ObjectEntrySet()) {
                List<Offer> offers = levels.computeIfAbsent(level.getIntKey(), key -> new ArrayList<>());
                for (ItemListing listing : level.getValue()) {
                    offers.addAll(offersOf(listing));
                }
            }
        }

        Map<Integer, List<Offer>> wandering = new LinkedHashMap<>();
        for (Int2ObjectMap.Entry<ItemListing[]> level
                : VillagerTrades.WANDERING_TRADER_TRADES.int2ObjectEntrySet()) {
            List<Offer> offers = wandering.computeIfAbsent(level.getIntKey(), key -> new ArrayList<>());
            for (ItemListing listing : level.getValue()) {
                offers.addAll(offersOf(listing));
            }
        }
        professions.put("minecraft:wandering_trader", wandering);

        StringBuilder json = new StringBuilder();
        json.append("{\n");
        List<String> names = new ArrayList<>(professions.keySet());
        names.sort(Comparator.naturalOrder());
        for (int i = 0; i < names.size(); i++) {
            String profession = names.get(i);
            json.append("  \"").append(escape(profession)).append("\": {\n");
            Map<Integer, List<Offer>> levels = professions.get(profession);
            List<Integer> keys = new ArrayList<>(levels.keySet());
            keys.sort(Comparator.naturalOrder());
            for (int j = 0; j < keys.size(); j++) {
                Integer level = keys.get(j);
                json.append("    \"").append(level).append("\": [");
                List<Offer> offers = levels.get(level);
                for (int k = 0; k < offers.size(); k++) {
                    json.append(k == 0 ? "\n" : ",\n");
                    json.append("      ").append(offers.get(k).toJson());
                }
                json.append(offers.isEmpty() ? "]" : "\n    ]");
                json.append(j + 1 < keys.size() ? ",\n" : "\n");
            }
            json.append("  }");
            json.append(i + 1 < names.size() ? ",\n" : "\n");
        }
        json.append("}\n");
        Files.writeString(path, json.toString(), StandardCharsets.UTF_8);
    }

    private static List<Offer> offersOf(ItemListing listing) {
        // 附魔物品的价格在 getOffer 里是「基础价 + 附魔等级」，构造参数才是基础价。
        // 这一类的 getOffer 会成功返回，不能等它失败再回退。
        if (listing.getClass().getSimpleName().endsWith("EnchantedItemForEmeralds")) {
            List<Offer> preferred = enchantedItemOffer(listing);
            if (preferred != null) {
                return preferred;
            }
        }
        try {
            MerchantOffer offer = listing.getOffer(null, RANDOM);
            if (offer != null) {
                List<Offer> result = new ArrayList<>(1);
                result.add(Offer.fromMerchantOffer(offer, listing));
                return result;
            }
        } catch (Throwable ignored) {
            // 需要实体的条目（藏宝图）会在这里抛 NPE，走字段回退。
        }
        List<Offer> fallback = fallback(listing);
        if (fallback != null) {
            return fallback;
        }
        List<Offer> unresolved = new ArrayList<>(1);
        unresolved.add(Offer.unresolved(listing));
        return unresolved;
    }

    private static List<Offer> fallback(ItemListing listing) {
        String simple = listing.getClass().getSimpleName();
        if (simple.endsWith("EmeraldsForVillagerTypeItem")) {
            return villagerTypeOffers(listing);
        }
        if (simple.endsWith("EnchantedItemForEmeralds")) {
            return enchantedItemOffer(listing);
        }
        if (simple.endsWith("TreasureMapForEmeralds")) {
            return treasureMapOffer(listing);
        }
        return null;
    }

    /**
     * {@code EnchantedItemForEmeralds.getOffer} 的价格是「基础价 + 附魔等级」，
     * 构造参数才是基础价；读字段得到与源码同义的值。
     */
    private static List<Offer> enchantedItemOffer(ItemListing listing) {
        try {
            ItemStack item = (ItemStack) field(listing, "itemStack");
            int base = (Integer) field(listing, "baseEmeraldCost");
            int maxUses = (Integer) field(listing, "maxUses");
            int xp = (Integer) field(listing, "villagerXp");
            float multiplier = (Float) field(listing, "priceMultiplier");
            List<Offer> offers = new ArrayList<>(1);
            offers.add(Offer.of(
                    Shape.of(listing),
                    Stack.of(Items.EMERALD, base),
                    null,
                    Stack.of(item),
                    maxUses,
                    xp,
                    multiplier,
                    "fields"));
            return offers;
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static List<Offer> villagerTypeOffers(ItemListing listing) {
        try {
            Map<Object, Item> trades = (Map<Object, Item>) field(listing, "trades");
            int cost = (Integer) field(listing, "cost");
            int maxUses = (Integer) field(listing, "maxUses");
            int xp = (Integer) field(listing, "villagerXp");
            List<Offer> offers = new ArrayList<>(trades.size());
            for (Item item : trades.values()) {
                offers.add(Offer.of(
                        Shape.of(listing),
                        Stack.of(item, cost),
                        null,
                        Stack.of(Items.EMERALD, 1),
                        maxUses,
                        xp,
                        0.05f,
                        "fields"));
            }
            return offers;
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            return null;
        }
    }

    private static List<Offer> treasureMapOffer(ItemListing listing) {
        try {
            int cost = (Integer) field(listing, "emeraldCost");
            int maxUses = (Integer) field(listing, "maxUses");
            int xp = (Integer) field(listing, "villagerXp");
            List<Offer> offers = new ArrayList<>(1);
            offers.add(Offer.of(
                    Shape.of(listing),
                    Stack.of(Items.EMERALD, cost),
                    Stack.of(Items.COMPASS, 1),
                    Stack.of(Items.FILLED_MAP, 1),
                    maxUses,
                    xp,
                    0.2f,
                    "fields"));
            return offers;
        } catch (ReflectiveOperationException | RuntimeException ignored) {
            return null;
        }
    }

    private static Object field(Object instance, String name) throws ReflectiveOperationException {
        Field field = instance.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field.get(instance);
    }

    private static String floatText(float value) {
        if (Float.isNaN(value) || Float.isInfinite(value)) {
            return "null";
        }
        return Float.toString(value);
    }

    private static String jsonString(String text) {
        return text == null ? "null" : "\"" + escape(text) + "\"";
    }

    private static String escape(String text) {
        StringBuilder out = new StringBuilder(text.length());
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                case '\n' -> out.append("\\n");
                case '\r' -> out.append("\\r");
                case '\t' -> out.append("\\t");
                default -> {
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        return out.toString();
    }

    private record BlockData(float hardness, float resistance, boolean requiresTool) {
    }

    private record Shape(String name) {
        static Shape of(ItemListing listing) {
            return new Shape(listing.getClass().getSimpleName());
        }
    }

    private record Stack(String item, int count) {
        static Stack of(Item item, int count) {
            ResourceLocation id = Registry.ITEM.getKey(item);
            return new Stack(id == null ? "unknown" : id.toString(), count);
        }

        static Stack of(ItemStack stack) {
            if (stack == null || stack.isEmpty()) {
                return null;
            }
            return of(stack.getItem(), stack.getCount());
        }

        String toJson() {
            return "{\"item\": \"" + escape(item) + "\", \"count\": " + count + "}";
        }
    }

    private record Offer(
            Shape shape,
            Stack costA,
            Stack costB,
            Stack result,
            int maxUses,
            int xp,
            float priceMultiplier,
            String source,
            String giveVariant,
            String payVariant,
            boolean priceRandom) {

        static Offer fromMerchantOffer(MerchantOffer offer, ItemListing listing) {
            Shape shape = Shape.of(listing);
            return new Offer(
                    shape,
                    Stack.of(offer.getCostA()),
                    Stack.of(offer.getCostB()),
                    Stack.of(offer.getResult()),
                    offer.getMaxUses(),
                    offer.getXp(),
                    offer.getPriceMultiplier(),
                    "offer",
                    giveVariantOf(shape),
                    payVariantOf(shape),
                    priceRandomOf(shape));
        }

        static Offer of(
                Shape shape,
                Stack costA,
                Stack costB,
                Stack result,
                int maxUses,
                int xp,
                float priceMultiplier,
                String source) {
            return new Offer(
                    shape, costA, costB, result, maxUses, xp, priceMultiplier, source,
                    giveVariantOf(shape), payVariantOf(shape), priceRandomOf(shape));
        }

        static Offer unresolved(ItemListing listing) {
            Shape shape = Shape.of(listing);
            return new Offer(
                    shape, null, null, null, 0, 0, 0.0f, "unresolved",
                    giveVariantOf(shape), payVariantOf(shape), priceRandomOf(shape));
        }

        // 产出物带随机属性的形态固定：到这些类才有变体，其余为 null。
        private static String giveVariantOf(Shape shape) {
            String name = shape == null ? "" : shape.name();
            return switch (name) {
                case "EnchantedItemForEmeralds", "EnchantBookForEmeralds" -> "随机附魔";
                case "DyedArmorForEmeralds" -> "随机染色";
                case "SuspiciousStewForEmerald" -> "带随机效果";
                case "TippedArrowForItemsAndEmeralds" -> "带随机药水";
                case "TreasureMapForEmeralds" -> "指向指定结构";
                default -> null;
            };
        }

        private static String payVariantOf(Shape shape) {
            String name = shape == null ? "" : shape.name();
            return switch (name) {
                case "EnchantBookForEmeralds" -> "数量随附魔等级浮动";
                default -> null;
            };
        }

        /** 附魔书的绿宝石数量在 getOffer 里随机生成，没有构造成本可回退。 */
        private static boolean priceRandomOf(Shape shape) {
            return shape != null && "EnchantBookForEmeralds".equals(shape.name());
        }

        String toJson() {
            String shapeName = shape == null ? "" : shape.name();
            StringBuilder out = new StringBuilder();
            out.append("{\"shape\": \"").append(escape(shapeName)).append("\", ");
            out.append("\"cost_a\": ").append(costA == null ? "null" : costA.toJson()).append(", ");
            out.append("\"cost_b\": ").append(costB == null ? "null" : costB.toJson()).append(", ");
            out.append("\"result\": ").append(result == null ? "null" : result.toJson()).append(", ");
            out.append("\"max_uses\": ").append(maxUses).append(", ");
            out.append("\"xp\": ").append(xp).append(", ");
            out.append("\"price_multiplier\": ").append(floatText(priceMultiplier)).append(", ");
            out.append("\"give_variant\": ").append(jsonString(giveVariant)).append(", ");
            out.append("\"pay_variant\": ").append(jsonString(payVariant)).append(", ");
            out.append("\"price_random\": ").append(priceRandom).append(", ");
            out.append("\"source\": \"").append(source).append("\"}");
            return out.toString();
        }
    }
}
