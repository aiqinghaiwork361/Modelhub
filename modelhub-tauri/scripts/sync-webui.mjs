// Build React assets and stage the complete Python API runtime for Tauri bundling.
import { cpSync, mkdirSync, existsSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
const root=join(dirname(fileURLToPath(import.meta.url)),"..");
const repo=join(root,"..");
const ui=join(repo,"modelhub-ui");
const web=process.env.MODELHUB_WEBUI_DIR||join(repo,"modelhub-webui");
const dist=join(ui,"dist");
execFileSync(process.platform==="win32"?"npm.cmd":"npm",["run","build"],{cwd:ui,stdio:"inherit"});
if(!existsSync(dist))throw new Error("React production build did not produce modelhub-ui/dist");
const frontend=join(root,"web-dist");
rmSync(frontend,{recursive:true,force:true});mkdirSync(frontend,{recursive:true});
cpSync(dist,frontend,{recursive:true});
const bundle=join(root,"webui-bundle");
rmSync(bundle,{recursive:true,force:true});mkdirSync(bundle,{recursive:true});
cpSync(web,bundle,{recursive:true,filter:(src)=>!src.includes("__pycache__")&&!/[\\\\/]tests[\\\\/]/.test(src)&&!src.endsWith(".pyc")&&!src.endsWith(".sqlite3")&&!src.endsWith(".sqlite3-wal")&&!src.endsWith(".sqlite3-shm")&&!/[\\/](settings|state|dl_state|chats)\\.json$/.test(src)});
console.log("staged React dist and FastAPI backend:",bundle);
