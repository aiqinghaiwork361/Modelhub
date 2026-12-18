import { invoke, isTauri } from "@tauri-apps/api/core";
export type ModelItem={id:string;name:string;engine:string;size?:string;tag?:string;speed?:string;ctx?:string;ctx_tokens?:number;note?:string;first_load?:string;ram_gib?:number;vram_gib?:number;file?:string;exists?:boolean;startable?:boolean;placement?:string};
export type EngineItem={id:string;name:string;desc?:string;path?:string;kind?:string;port?:number;online?:boolean;health?:string};
export type Hardware={gpu?:string|null;vram_used?:number|null;vram_total?:number|null;gpu_util?:number|null;temp?:number|null;ram_total?:number|null;ram_free?:number|null;d_free?:number|null;cpu_pct?:number|null;cpu_name?:string|null;power?:number|null;power_max?:number|null};
export type ServiceStatus={p3425?:boolean;p8080?:boolean;running?:string|null;external?:{id?:string;model?:string}|null};
export type ChatMessage={role:"user"|"assistant"|"system";content:string;model?:string};
export type ChatSession={id:string;name:string;msgs:ChatMessage[]};
export type DownloadJob={id:string;repo?:string;file?:string;dest?:string;status?:string;progress?:number;error?:string;kind?:string};
let rootPromise:Promise<string>|undefined;
async function apiRoot(){if(!rootPromise)rootPromise=isTauri()?invoke<string>("backend_api_url"):Promise.resolve("");return rootPromise;}
async function request<T>(path:string,init?:RequestInit):Promise<T>{
 const root=await apiRoot();
 const response=await fetch(root+path,{...init,headers:{Accept:"application/json",...(init?.body?{"Content-Type":"application/json"}:{}),...init?.headers}});
 if(!response.ok){let detail="";try{detail=JSON.stringify(await response.json());}catch{}throw new Error(`API ${response.status}: ${detail||path}`);}
 return response.json() as Promise<T>;
}
const post=<T,>(path:string,body:unknown={})=>request<T>(path,{method:"POST",body:JSON.stringify(body)});
export const api={
 health:async()=>{if(isTauri()&&!await invoke<boolean>("backend_health"))throw new Error("Tauri IPC: FastAPI backend unavailable");return request<{ok:boolean;service:string}>("/api/health");},
 models:()=>request<{models:ModelItem[];running:string|null;last?:string}>("/api/models"),
 engines:()=>request<{engines:EngineItem[]}>("/api/engines"),
 hardware:()=>request<Hardware>("/api/hw"),
 status:()=>request<ServiceStatus>("/api/status"),
 start:(id:string,switchModel=false,force=false)=>post<{ok?:boolean;error?:string;hint?:string}>("/api/start",{id,switch:switchModel,force}),
 stop:()=>post<{ok?:boolean;error?:string;hint?:string}>("/api/stop"),
 chats:()=>request<{sessions:ChatSession[]}>("/api/chats"),
 chatMutation:(payload:Record<string,unknown>)=>post<{ok:boolean;sessions:ChatSession[]}>("/api/chats",payload),
 sendChat:(messages:ChatMessage[])=>post<{ok:boolean;reply:string;model?:string;seconds?:number}>("/api/chat",{messages}),
 downloads:()=>request<{jobs:DownloadJob[]}>("/api/dl"),
 addDownload:(payload:{repo:string;file?:string;dest?:string;quant?:string})=>post("/api/dl/add",{kind:"download",...payload}),
 downloadAction:(action:"pause"|"cancel"|"retry",id:string)=>post(`/api/dl/${action}`,{id})
};
