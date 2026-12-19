import {invoke,isTauri} from "@tauri-apps/api/core";
export type ModelItem={id:string;name:string;engine:string;size?:string;tag?:string;speed?:string;ctx?:string;ctx_tokens?:number;note?:string;first_load?:string;ram_gib?:number;vram_gib?:number;file?:string;exists?:boolean;startable?:boolean;placement?:string};
export type VramSettings={preset:"max"|"balanced"|"safe"|"manual"|"off";reserve_mb:number;budget_mb:number};
export type EngineItem={id:string;name:string;desc?:string;path?:string;kind?:string;port?:number;online?:boolean;health?:string};
export type Hardware={gpu?:string|null;vram_used?:number|null;vram_total?:number|null;gpu_util?:number|null;temp?:number|null;ram_total?:number|null;ram_free?:number|null;d_free?:number|null;cpu_pct?:number|null;cpu_name?:string|null;power?:number|null;power_max?:number|null};
export type ServiceStatus={p3425?:boolean;p8080?:boolean;running?:string|null;external?:{id?:string;model?:string}|null};
export type ChatMessage={role:"user"|"assistant"|"system";content:string;model?:string};
export type ChatSession={id:string;name:string;msgs:ChatMessage[]};
export type DownloadJob={id:string;repo?:string;file?:string;dest?:string;status?:string;progress?:number;error?:string;kind?:string};
let rootPromise:Promise<string>|undefined,tokenPromise:Promise<string>|undefined;
async function root(){return rootPromise??=(isTauri()?invoke<string>("backend_api_url"):Promise.resolve(""))}
async function token(){return tokenPromise??=(async()=>{if(isTauri())return invoke<string>("backend_api_token");const r=await fetch((await root())+"/api/bootstrap");if(!r.ok)throw new Error("本地 API 配对失败");return (await r.json()).token as string})()}
async function request<T>(path:string,init?:RequestInit):Promise<T>{const [r,t]=await Promise.all([root(),token()]);const res=await fetch(r+path,{...init,headers:{Accept:"application/json",Authorization:"Bearer "+t,...(init?.body?{"Content-Type":"application/json"}:{}),...init?.headers}});if(!res.ok){let d="";try{d=JSON.stringify(await res.json())}catch{}throw new Error(`API ${res.status}: ${d||path}`)}return res.json() as Promise<T>}
const post=<T,>(path:string,body:unknown={})=>request<T>(path,{method:"POST",body:JSON.stringify(body)});
export const api={
health:async()=>{if(isTauri()&&!await invoke<boolean>("backend_health"))throw new Error("FastAPI backend unavailable");return request<{ok:boolean;service:string}>("/api/health")},
models:()=>request<{models:ModelItem[];running:string|null}>("/api/models"),engines:()=>request<{engines:EngineItem[]}>("/api/engines"),hardware:()=>request<Hardware>("/api/hw"),status:()=>request<ServiceStatus>("/api/status"),
start:(id:string,switchModel=false,force=false)=>post<any>("/api/start",{id,switch:switchModel,force}),stop:()=>post<any>("/api/stop"),
chats:()=>request<{sessions:ChatSession[]}>("/api/chats"),chatMutation:(p:Record<string,unknown>)=>post<{ok:boolean;sessions:ChatSession[]}>("/api/chats",p),sendChat:(messages:ChatMessage[])=>post<any>("/api/chat",{messages}),
downloads:()=>request<{jobs:DownloadJob[]}>("/api/dl"),addDownload:(p:{repo:string;file?:string;dest?:string;quant?:string})=>post<any>("/api/dl/add",p),downloadAction:(a:"pause"|"cancel"|"retry"|"clear",id="")=>post<any>("/api/dl/"+a,{id}),
settings:()=>request<{settings:Record<string,any>}>("/api/settings"),saveSettings:(p:Record<string,unknown>)=>post<any>("/api/settings",p),
agents:()=>request<{tasks:any[]}>("/api/agents"),agentAction:(p:Record<string,unknown>)=>post<any>("/api/agents",p),runAgent:(id:string,task:string)=>post<any>("/api/agents/run",{id,task}),agentTool:(p:Record<string,unknown>)=>post<any>("/api/agents/tool",p),
skills:()=>request<{skills:any[]}>("/api/skills"),skillAction:(p:Record<string,unknown>)=>post<any>("/api/skills",p),
workflows:()=>request<{items:any[]}>("/api/workflows"),workflowAction:(p:Record<string,unknown>)=>post<any>("/api/workflows",p),
deleteModel:(id:string)=>request<any>("/api/models/"+encodeURIComponent(id),{method:"DELETE"}),
logs:(model="")=>request<{model:string;log:string}>("/api/logs?model="+encodeURIComponent(model))
};