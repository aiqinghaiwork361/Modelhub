// 构建前把 Web 版后端同步进打包资源，保证桌面版与 Web 版同一套代码。
import { cpSync, mkdirSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = process.env.MODELHUB_WEBUI_DIR || join(root, "..", "modelhub-webui");
const dst = join(root, "webui-bundle");
mkdirSync(dst, { recursive: true });
for (const f of ["app.py", "engines.json", "models.json"]) {
  const from = join(src, f);
  if (!existsSync(from)) {
    console.error(`缺文件: ${from}（先确认 Web 版在 ${src}）`);
    process.exit(1);
  }
  cpSync(from, join(dst, f));
  console.log("synced", f);
}
