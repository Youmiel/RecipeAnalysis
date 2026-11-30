package dump;

import net.minecraft.SharedConstants;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.Bootstrap;
import net.minecraft.world.level.block.Block;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 26.3 运行期取值：方块硬度族。
 *
 * 26.3 的注册表入口是 {@code BuiltInRegistries.BLOCK}；其余三项 API 与 1.18.2 同名。
 * 交易在本版来自数据包，不在这个主类的范围里。
 */
public final class Dump263 {

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("用法: dump.Dump263 <输出目录>");
            System.exit(2);
        }
        Path out = Path.of(args[0]);
        Files.createDirectories(out);

        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();

        dumpBlocks(out.resolve("blocks.json"));
        System.err.println("dump 完成: " + out);
    }

    private static void dumpBlocks(Path path) throws IOException {
        Registry<Block> registry = BuiltInRegistries.BLOCK;
        Map<String, BlockData> rows = new LinkedHashMap<>();
        for (Block block : registry) {
            Identifier id = registry.getKey(block);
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

    private static String floatText(float value) {
        if (Float.isNaN(value) || Float.isInfinite(value)) {
            return "null";
        }
        return Float.toString(value);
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
}
