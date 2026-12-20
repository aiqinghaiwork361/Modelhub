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
if(process.platform==="win32") {
  execFileSync("cmd.exe",["/d","/s","/c","npm run build"],{cwd:ui,stdio:"inherit",windowsHide:true});
} else {
  execFileSync("npm",["run","build"],{cwd:ui,stdio:"inherit"});
}
if(!existsSync(dist))throw new Error("React production build did not produce modelhub-ui/dist");
const frontend=join(root,"web-dist");
rmSync(frontend,{recursive:true,force:true});mkdirSync(frontend,{recursive:true});
cpSync(dist,frontend,{recursive:true});
const bundle=join(root,"webui-bundle");
rmSync(bundle,{recursive:true,force:true});mkdirSync(bundle,{recursive:true});
cpSync(web,bundle,{recursive:true,filter:(src)=>!src.includes("__pycache__")&&!/[\\\\/]tests[\\\\/]/.test(src)&&!src.endsWith(".pyc")&&!src.endsWith(".sqlite3")&&!src.endsWith(".sqlite3-wal")&&!src.endsWith(".sqlite3-shm")&&!/[\\/](settings|state|dl_state|chats|agent|skills|schedules)\\.json$/.test(src)&&!src.endsWith("api.token")&&!src.endsWith("error.log")&&!/\\.(gguf|safetensors|basalt|part|bin|pt|pth|ckpt|model)$/i.test(src)});

// Copy the active Python installation into the app bundle so end users do not need Python preinstalled.
const py=process.env.PYTHON||"python";
const prefix=execFileSync(py,["-c","import sys;print(sys.prefix)"],{encoding:"utf8"}).trim();
const runtime=join(bundle,"python-runtime");
rmSync(runtime,{recursive:true,force:true});cpSync(prefix,runtime,{recursive:true,filter:(src)=>!src.includes("__pycache__")&&!src.endsWith(".pyc")});
execFileSync(py,["-m","pip","install","--disable-pip-version-check","--upgrade","--target",join(runtime,"Lib","site-packages"),"-r",join(web,"requirements.txt")],{stdio:"inherit"});
try{execFileSync(process.env.PYTHON||"python",[join(root,"scripts","make_icons.py")],{stdio:"inherit"});}catch(e){console.warn("icon generation skipped (needs Pillow):",e.message);}
console.log("staged React, Python runtime and FastAPI backend:",bundle);
