// 构建前把 Web 版后端同步进打包资源，保证桌面版与 Web 版同一套代码。
import { mkdirSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = process.env.MODELHUB_WEBUI_DIR || join(root, "..", "webui");
const dst = join(root, "webui-bundle");
mkdirSync(dst, { recursive: true });
for (const f of ["app.py", "engines.json", "models.json"]) {
  const from = join(src, f);
  if (!existsSync(from)) {
    console.error(`缺文件: ${from}（先确认 Web 版在 ${src}）`);
    process.exit(1);
  }
  let data = readFileSync(from);
  // 后端 load_json 用 encoding="utf-8" 读取，带 BOM 会静默抛异常回退成空表；
  // 同步时统一剥掉 UTF-8 BOM，保证桌面版不会读成 0 模型。
  if (f.endsWith(".json") && data[0] === 0xef && data[1] === 0xbb && data[2] === 0xbf) {
    data = data.subarray(3);
  }
  writeFileSync(join(dst, f), data);
  console.log("synced", f);
}
