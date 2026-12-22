from __future__ import annotations
import json, os, secrets, sys
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
import app as legacy
from modelhub_core.database import Database
from modelhub_core.paths import ensure_data_dir
from modelhub_core.engines.native import build_native_plan
from modelhub_core.services import agents as agent_service, skills as skill_service, workflows as workflow_service, settings as settings_service, logs as log_service, vram_plan as vram_plan_service
from modelhub_core.services.download_policy import build_public_download_job, is_retryable_public_download_job
from modelhub_core import model_catalog

DATA_DIR=Path(getattr(legacy,"DATA",ROOT)); DATA_HOME=ensure_data_dir()
DB_PATH=DATA_HOME/"modelhub.sqlite3"; TOKEN_PATH=DATA_HOME/"api.token"
def _token():
    DATA_HOME.mkdir(parents=True,exist_ok=True)
    try: return TOKEN_PATH.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value=secrets.token_urlsafe(32)
        try: fd=os.open(TOKEN_PATH,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError: return TOKEN_PATH.read_text(encoding="utf-8").strip()
        with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(value); f.flush(); os.fsync(f.fileno())
        return value
API_TOKEN=_token(); db=Database(DB_PATH)

def _sync_metadata_from_db(database, module=legacy):
    """SQLite is the single source of truth for model/engine metadata.

    Once migrated, DB rows (even an empty table after deleting everything)
    override the JSON manifests legacy loaded at import. JSON only seeds the
    DB on first migration. Lists are replaced in place because the legacy
    process manager/inspector hold references to the same list objects.
    """
    counts={}
    for kind,attr in (("models","MODELS"),("engines","ENGINES")):
        items=database.metadata(kind); current=getattr(module,attr)
        if items or database.has_migration(kind):
            current[:]=items
            database.record_migration(kind,len(items))
        elif current:
            database.replace_metadata(kind,list(current))
            database.record_migration(kind,len(current))
        counts[kind]=len(current)
    return counts

def _install_persistence_hooks(database):
    """Route every legacy save/load for migrated files to SQLite.

    After this, settings.json/schedules.json/models.json/engines.json/
    dl_state.json are never written again; they remain read-only migration
    fallbacks until the DB holds a value.
    """
    def metadata_load(kind,key):
        items=database.metadata(kind)
        return {key:items} if items or database.has_migration(kind) else None
    legacy.install_persistence_hooks(
        write_hooks={
            "settings.json":lambda value:database.set_json("settings",value),
            "schedules.json":lambda value:database.set_json("schedules",value),
            "models.json":lambda value:database.replace_metadata("models",value.get("models",[])),
            "engines.json":lambda value:database.replace_metadata("engines",value.get("engines",[])),
            "dl_state.json":lambda value:database.set_json("downloads",value),
            "agent.json":lambda value:database.set_json("agents",value),
            "skills.json":lambda value:database.set_json("skills",value),
        },
        load_hooks={
            "settings.json":lambda:database.get_json("settings"),
            "schedules.json":lambda:database.get_json("schedules"),
            "models.json":lambda:metadata_load("models","models"),
            "engines.json":lambda:metadata_load("engines","engines"),
            "dl_state.json":lambda:database.get_json("downloads"),
            "agent.json":lambda:database.get_json("agents"),
            "skills.json":lambda:database.get_json("skills"),
        })

try:
    models_manifest=Path(legacy.CONFIG)/"models.json"
    engines_manifest=Path(legacy.CONFIG)/"engines.json"
    if not models_manifest.exists(): models_manifest=ROOT/"models.json"
    if not engines_manifest.exists(): engines_manifest=ROOT/"engines.json"
    migration_counts=db.import_legacy_json(models_manifest,engines_manifest,DATA_DIR/"chats.json")
    migration_counts["state"]=db.import_legacy_state({"settings":Path(legacy.CONFIG)/"settings.json","state":Path(legacy.CONFIG)/"state.json",
        "downloads":DATA_DIR/"dl_state.json","agents":DATA_DIR/"agent.json","skills":DATA_DIR/"skills.json","schedules":Path(legacy.CONFIG)/"schedules.json"})
    migration_counts["metadata"]=_sync_metadata_from_db(db)
except (OSError,ValueError,TypeError,json.JSONDecodeError) as migration_error: migration_counts={"models":0,"engines":0,"sessions":0,"state":{},"error":str(migration_error)}
_saved_settings=db.get_json("settings")
if isinstance(_saved_settings,dict): legacy.settings.update(_saved_settings)
_install_persistence_hooks(db)
app=FastAPI(title="ModelHub Local API",version="1.1.0")
from modelhub_core.services.workflow_scheduler import WorkflowScheduler

def _workflow_state():
    value=db.get_json("schedules")
    return value if isinstance(value,dict) else legacy.load_json("schedules.json", {"items": []})

def _execute_scheduled_workflow(item):
    action=item.get("action") or {}
    if action.get("type") != "agent_tool":
        return {"ok": False, "error": "Unsupported workflow action"}
    try:
        return agent_service.run_tool(str(action.get("tool", "")), action.get("arguments") or {},
            work_dir=str(legacy.settings.get("work_dir") or ""), approved=action.get("approved") is True)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

workflow_scheduler=WorkflowScheduler(_workflow_state, lambda value: db.set_json("schedules", value), _execute_scheduled_workflow)

@app.on_event("startup")
def _start_workflow_scheduler(): workflow_scheduler.start()

@app.on_event("shutdown")
def _stop_workflow_scheduler(): workflow_scheduler.stop()

ORIGINS={"http://127.0.0.1:5173","http://localhost:5173","tauri://localhost","http://tauri.localhost"}
app.add_middleware(CORSMiddleware,allow_origins=sorted(ORIGINS),allow_credentials=False,allow_methods=["GET","POST","DELETE","OPTIONS"],allow_headers=["Authorization","Content-Type","Accept"])
@app.middleware("http")
async def local_auth(request:Request,call_next):
    origin=request.headers.get("origin","")
    if request.url.path=="/api/bootstrap":
        if origin not in {"http://127.0.0.1:5173","http://localhost:5173"} or not request.headers.get("host","").startswith(("127.0.0.1:","localhost:")):
            return JSONResponse({"detail":"Local development origin required"},status_code=403)
    elif request.method!="OPTIONS":
        if not secrets.compare_digest(request.headers.get("authorization","").removeprefix("Bearer ").strip(),API_TOKEN):
            return JSONResponse({"detail":"Local API token required"},status_code=401)
        if origin and origin not in ORIGINS: return JSONResponse({"detail":"Origin not allowed"},status_code=403)
    return await call_next(request)
class Action(BaseModel):
    id:str=""; op:str=""; idx:int=-1; name:str=""; content:str=""; msg:dict[str,Any]=Field(default_factory=dict)
    messages:list[dict[str,Any]]=Field(default_factory=list); switch:bool=False; force:bool=False
    repo:str=""; url:str=""; file:str=""; dest:str=""; quant:str=""; kind:str="download"; task:str=""
def safe_settings():
    value=dict(legacy.settings)
    for key in ("hf_token","api_key","token"):
        if key in value: value[key+"_set"]=bool(value.pop(key))
    if "third_party" in value:
        value["third_party"]=[{k:v for k,v in x.items() if k not in ("key","api_key","token")}|{"has_key":bool(x.get("key") or x.get("api_key") or x.get("token"))} for x in value["third_party"]]
    if "push" in value:
        value["push_configured"]=any(bool(v) for v in value.pop("push",{}).values())
    value["vram"]=vram_plan_service.normalize_vram(value.get("vram"))
    if isinstance(value.get("downloads"),dict):
        downloads=dict(value["downloads"])
        downloads["proxy_configured"]=bool(downloads.pop("proxy", ""))
        downloads.pop("proxies",None)
        value["downloads"]=downloads
    return value
@app.get("/api/bootstrap")
def bootstrap(): return {"token":API_TOKEN}
@app.get("/api/health")
def health(): return {"ok":True,"service":"modelhub-api","database":str(DB_PATH),"migration":migration_counts,"schema":3}
@app.get("/api/models")
def models():
    # legacy.MODELS is injected from SQLite at startup and every legacy
    # registration/removal writes back through the DB persistence hooks, so
    # this list is the DB truth; disk discovery adds unregistered files.
    registered = {str(m.get("id")): m for m in legacy.MODELS if m.get("id")}
    items = []
    for model in legacy.installed_models():
        raw = registered.get(str(model.get("id")), {})
        size_gib = model.get("size_gib")
        item = {
            "id": model.get("id"),
            "name": model.get("name"),
            "engine": model.get("engine"),
            "size": f"{size_gib} GiB" if size_gib is not None else "大小未知",
            "size_gib": size_gib,
            "tag": model.get("tag"),
            "speed": model.get("speed"),
            "ctx": raw.get("ctx", "未知"),
            "ctx_tokens": raw.get("ctx_tokens", 0),
            "note": model.get("note"),
            "first_load": raw.get("first_load"),
            "ram_gib": model.get("ram_gib"),
            "vram_gib": model.get("vram_gib"),
            "file": model.get("path"),
            "kind": model.get("kind"),
            "exists": bool(model.get("exists")),
            "startable": bool(model.get("startable")),
            "startable_reason": model.get("startable_reason", ""),
            "registered": bool(model.get("registered", model.get("tag") != "未登记")),
            "deletable": bool(model.get("deletable", True)),
            "placement": model.get("placement"),
        }
        items.append(item)
    return {"models": items, "running": legacy.live_running(), "last": legacy.state.get("last")}
@app.delete("/api/models/{model_id}")
def delete_model(model_id: str):
    result = legacy.remove_model(model_id)
    if result.get("ok"):
        db.delete_metadata("models", model_id)
        return result
    message = str(result.get("error") or "Model not found")
    status = 404 if ("没找到" in message or "已不存在" in message) else 400
    raise HTTPException(status, detail=message)


@app.get("/api/engines")
def engines():
    source=legacy.ENGINES  # injected from SQLite at startup; empty means empty
    return {"engines":[{**e,"online":legacy.http_ok(e["health"]) if e.get("health") else False} for e in source]}
@app.get("/api/hw")
def hw(): return legacy.hw()
@app.get("/api/status")
def status():
    cur=legacy.live_running()
    return {"p3425":legacy.port_open(legacy.settings.get("gateway_port",3425)),"p8080":legacy.port_open(legacy.settings.get("api_port",8080)),
        "api_port":legacy.settings.get("api_port",8080),"gateway_port":legacy.settings.get("gateway_port",3425),"running":cur,
        "last":legacy.state.get("last"),"external":legacy.ext_running() if not cur else None}
@app.post("/api/start")
def start(b:Action):
    m=next((x for x in legacy.MODELS if x.get("id")==b.id),None)
    if m and m.get("cmd"):
        try: build_native_plan(m,api_port=int(legacy.settings.get("api_port",8080)),context=int(legacy.settings.get("ctx",131072)))
        except ValueError as e: raise HTTPException(400,str(e)) from e
    return legacy.start_model(b.id,b.switch,b.force)
@app.post("/api/stop")
def stop(): return legacy.stop_model()
@app.get("/api/chats")
def chats(): return {"sessions":db.sessions()}
@app.post("/api/chats")
def chats_mutate(b:Action):
    try: return db.mutate_sessions(b.model_dump())
    except (ValueError,KeyError) as e: raise HTTPException(400,str(e)) from e
@app.post("/api/chat")
def chat(b:Action):
    r=legacy.chat(b.messages or [{"role":"user","content":b.content}])
    if not r.get("ok"): raise HTTPException(503,detail=r)
    return r
@app.get("/api/dl")
def downloads():
    d=legacy.dl_state()
    jobs=[]
    for job in d.get("jobs",[]):
        total=int(job.get("total") or 0); done=int(job.get("done") or job.get("downloaded") or 0)
        public_job=legacy.public_download_job(job)
        public_job["progress"]=round(done*100/total,1) if total else None
        jobs.append(public_job)
    return {"jobs": jobs}  # never expose persisted URLs, tokens, headers, or absolute paths
@app.post("/api/dl/add")
def dl_add(b:Action):
    try:
        job = build_public_download_job(b.model_dump())
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    return legacy.dl_add(job)
@app.post("/api/dl/{action}")
def dl_action(action:str,b:Action):
    funcs={"pause":legacy.dl_pause,"cancel":legacy.dl_cancel,"retry":legacy.dl_retry,"clear":legacy.dl_clear}
    if action not in funcs: raise HTTPException(404,"Unknown download action")
    if action == "retry":
        job = next((item for item in legacy.dl_state().get("jobs", []) if item.get("id") == b.id), None)
        if not is_retryable_public_download_job(job):
            raise HTTPException(403, "Only ordinary Hugging Face download jobs can be retried")
    return funcs[action](b.id) if action!="clear" else funcs[action]()
@app.get("/api/settings")
def settings_get(): return {"settings":safe_settings()}
@app.post("/api/settings")
def settings_update(body:dict[str,Any]):
    allowed=("ctx","temperature","max_tokens","preset","api_port","gateway_port","downloads","third_party","skills","push","alerts","run","model_settings","work_dir","font_scale","language","close_to_tray","theme","engine_paths","model_dir","model_dirs","art_dir","accel","cpu_engine","hf_mirror","hf_token","hf_endpoint","gh_prefix","autostart","tray","system_prompt","vram")
    updated,error=settings_service.update(legacy.settings,body,legacy.validate_settings,allowed)
    if error: raise HTTPException(400,detail=error)
    legacy.settings.update(updated); db.set_json("settings",legacy.settings)  # DB only, no settings.json dual-write
    return {"ok":True,"settings":safe_settings()}
@app.post("/api/vram/plan")
def vram_plan(body:dict[str,Any]):
    """显存预算计划：model_id 或 size_gib/layers 直给；total 缺省用 hw() 实测。"""
    model={}
    model_id=str(body.get("model_id") or "")
    if model_id:
        entry=next((m for m in legacy.MODELS if str(m.get("id"))==model_id),None)
        if entry is None:
            entry=next((m for m in legacy.installed_models() if str(m.get("id"))==model_id),None)
        if entry is None: raise HTTPException(404,detail="模型不存在")
        model={key:entry.get(key) for key in ("size_gib","layers","moe","experts","engine","expert_fraction")}
        file_path=str(entry.get("file") or entry.get("path") or "")
        if file_path.lower().endswith(".gguf") and not model.get("layers"):
            model.update(model_catalog.gguf_meta(file_path))
        if not model.get("size_gib") and file_path:
            try: model["size_gib"]=round(os.path.getsize(file_path)/2**30,2)
            except OSError: pass
    for key in ("size_gib","layers","moe","experts","engine","expert_fraction","kv_bytes_per_token_per_layer"):
        if body.get(key) is not None: model[key]=body[key]
    if not model.get("size_gib"):
        raise HTTPException(400,detail="给 model_id 或 size_gib 才能算显存计划")
    total=body.get("total_vram_mb"); used=body.get("used_mb")
    if total is None or used is None:
        hardware=legacy.hw()
        if total is None: total=hardware.get("vram_total")
        if used is None: used=hardware.get("vram_used")
    settings=dict(legacy.settings)
    if isinstance(body.get("vram"),dict):  # 预览未保存的设置
        settings["vram"]={**vram_plan_service.normalize_vram(settings.get("vram")),**body["vram"]}
    result=vram_plan_service.plan(model,total_vram_mb=total,used_mb=used,
        settings=settings,ctx=body.get("ctx"),kv_type=body.get("kv_type"))
    return {"ok":True,"plan":result}
@app.get("/api/agents")
def agents_get(): return {"tasks":db.get_json("agents",legacy.agent_load()).get("tasks",[])}
@app.post("/api/agents")
def agents_update(body:dict[str,Any]):
    try:
        value=agent_service.mutate(db.get_json("agents",legacy.agent_load()),body)
    except (ValueError,KeyError) as e: raise HTTPException(400,detail=str(e)) from e
    db.set_json("agents",value); return {"ok":True,**value}
@app.post("/api/agents/run")
def agents_run(b:Action):
    current=db.get_json("agents",legacy.agent_load())
    try:
        value,result=agent_service.execute(current,b.id,b.task,
            model_ready=legacy.port_open(legacy.settings.get("api_port",8080)),
            work_dir=str(legacy.settings.get("work_dir") or ""),
            chat=legacy.chat)
    except (ValueError,KeyError) as e: raise HTTPException(400,detail=str(e)) from e
    db.set_json("agents",value)
    if not result.get("ok") and result.get("error")=="模型还没就绪": raise HTTPException(503,detail=result)
    return result
@app.post("/api/agents/tool")
def agents_tool(body:dict[str,Any]):
    # Read-only workspace tools are immediately available; writes require an
    # explicit approval flag from the user-facing confirmation step.
    try:
        result=agent_service.run_tool(str(body.get("tool", "")), body.get("arguments") or {},
            work_dir=str(legacy.settings.get("work_dir") or ""), approved=body.get("approved") is True)
    except (ValueError, OSError) as e:
        raise HTTPException(400,detail=str(e)) from e
    return result

@app.get("/api/skills")
def skills_get(): return {"skills":db.get_json("skills",legacy.skills_load()).get("skills",[])}
@app.post("/api/skills")
def skills_update(body:dict[str,Any]):
    try: value=skill_service.mutate(db.get_json("skills",legacy.skills_load()),body)
    except (ValueError,KeyError) as e: raise HTTPException(400,detail=str(e)) from e
    db.set_json("skills",value); return {"ok":True,**value}
@app.get("/api/workflows")
def workflows_get(): return {"items":_workflow_state().get("items",[])}
@app.post("/api/workflows")
def workflows_update(body:dict[str,Any]):
    try: value=workflow_service.mutate(_workflow_state(),body)
    except (ValueError,KeyError) as e: raise HTTPException(400,detail=str(e)) from e
    db.set_json("schedules",value); workflow_scheduler.notify(); return {"ok":True,**value}  # DB only, no schedules.json dual-write
@app.get("/api/logs")
def logs(model:str=""):
    mid=model or legacy.state.get("running") or legacy.state.get("last")
    return {"model":mid,"log":legacy.log_tail(mid) if mid else ""}
