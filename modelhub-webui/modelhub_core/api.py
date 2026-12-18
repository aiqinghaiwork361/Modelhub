"""FastAPI bridge for the existing ModelHub runtime."""
from __future__ import annotations
import sys
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import app as legacy  # noqa: E402
from modelhub_core.database import Database  # noqa: E402
from modelhub_core.paths import ensure_data_dir  # noqa: E402
from modelhub_core.engines.native import build_native_plan  # noqa: E402

DATA_DIR = Path(getattr(legacy, "DATA", ROOT))
DB_PATH = ensure_data_dir() / "modelhub.sqlite3"
db = Database(DB_PATH)
try:
    migration_counts = db.import_legacy_json(ROOT/"models.json", ROOT/"engines.json", DATA_DIR/"chats.json")
except (OSError, ValueError, TypeError):
    migration_counts = {"models":0,"engines":0,"sessions":0}

app = FastAPI(title="ModelHub Local API",version="1.0.0")
app.add_middleware(CORSMiddleware,allow_origins=["http://127.0.0.1:5173","tauri://localhost","http://tauri.localhost"],allow_credentials=False,allow_methods=["GET","POST"],allow_headers=["Content-Type","Accept"])

class Action(BaseModel):
    id:str=""; op:str=""; idx:int=-1; name:str=""; content:str=""
    msg:dict[str,Any]=Field(default_factory=dict)
    messages:list[dict[str,Any]]=Field(default_factory=list)
    switch:bool=False; force:bool=False
    repo:str=""; url:str=""; file:str=""; dest:str=""; quant:str=""; kind:str="download"

@app.get("/api/health")
def health():
    return {"ok":True,"service":"modelhub-api","database":str(DB_PATH),"migration":migration_counts}

@app.get("/api/models")
def models():
    hardware=legacy.hw(); items=[]
    for model in legacy.MODELS:
        item={k:model.get(k) for k in ("id","name","engine","size","size_gib","tag","speed","ctx","ctx_tokens","note","first_load","ram_gib","vram_gib","file")}
        item.update(exists=Path(model.get("file","")).exists(),startable=bool(model.get("cmd")),placement=legacy.placement(model,hardware))
        items.append(item)
    return {"models":items,"running":legacy.live_running(),"last":legacy.state.get("last")}

@app.get("/api/engines")
def engines():
    return {"engines":[{**e,"online":legacy.http_ok(e["health"]) if e.get("health") else False} for e in legacy.ENGINES]}

@app.get("/api/hw")
def hardware(): return legacy.hw()

@app.get("/api/status")
def status():
    current=legacy.live_running()
    return {"p3425":legacy.port_open(legacy.settings.get("gateway_port",3425)),"p8080":legacy.port_open(legacy.settings.get("api_port",8080)),
            "api_port":legacy.settings.get("api_port",8080),"gateway_port":legacy.settings.get("gateway_port",3425),
            "running":current,"last":legacy.state.get("last"),"external":legacy.ext_running() if not current else None}

@app.post("/api/start")
def start(body:Action):
    model=next((m for m in legacy.MODELS if m.get("id")==body.id),None)
    if model and model.get("cmd"):
        # Validate and preserve the native argv contract before handing lifecycle ownership to the
        # proven legacy supervisor (which also performs RAM/VRAM checks and Windows job flags).
        try:
            build_native_plan(model,api_port=int(legacy.settings.get("api_port",8080)),context=int(legacy.settings.get("ctx",131072)))
        except ValueError as error:
            raise HTTPException(status_code=400,detail=str(error)) from error
    return legacy.start_model(body.id,body.switch,body.force)

@app.post("/api/stop")
def stop():
    # Legacy supervisor retains existing PID ownership semantics; external model handling is unchanged.
    return legacy.stop_model()

@app.get("/api/chats")
def chats(): return {"sessions":db.sessions()}

@app.post("/api/chats")
def chats_mutate(body:Action): return db.mutate_sessions(body.model_dump())

@app.post("/api/chat")
def chat(body:Action):
    result=legacy.chat(body.messages or [{"role":"user","content":body.content}])
    if not result.get("ok"): raise HTTPException(status_code=503,detail=result)
    return result

@app.get("/api/dl")
def downloads():
    data=legacy.dl_state()
    for job in data.get("jobs",[]):
        total=int(job.get("total") or 0); done=int(job.get("done") or job.get("downloaded") or 0)
        job["progress"]=round(done*100/total,1) if total>0 else None
    return data

@app.post("/api/dl/add")
def download_add(body:Action):
    return legacy.dl_add({"kind":"download","repo":body.repo,"url":body.url,"file":body.file,"dest":body.dest,"quant":body.quant})

@app.post("/api/dl/pause")
def download_pause(body:Action): return legacy.dl_pause(body.id)

@app.post("/api/dl/cancel")
def download_cancel(body:Action): return legacy.dl_cancel(body.id)

@app.post("/api/dl/retry")
def download_retry(body:Action): return legacy.dl_retry(body.id)
