export type ModelItem = {
  id: string; name: string; engine: string; size?: string; tag?: string;
  speed?: string; ctx?: string; ctx_tokens?: number; note?: string;
  first_load?: string; ram_gib?: number; vram_gib?: number; file?: string;
  exists?: boolean; startable?: boolean; placement?: string;
};
export type EngineItem = {
  id: string; name: string; desc?: string; path?: string; kind?: string;
  port?: number; online?: boolean; health?: string;
};
export type Hardware = {
  gpu?: string | null; vram_used?: number | null; vram_total?: number | null;
  gpu_util?: number | null; temp?: number | null; ram_total?: number | null;
  ram_free?: number | null; d_free?: number | null; cpu_pct?: number | null;
  cpu_name?: string | null; power?: number | null; power_max?: number | null;
};
export type ServiceStatus = {
  p3425?: boolean; p8080?: boolean; running?: string | null;
  external?: { id?: string; model?: string } | null;
};
async function get<T>(path: string): Promise<T> {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error(`本地服务请求失败（${response.status}）：${path}`);
  return response.json() as Promise<T>;
}
export const api = {
  models: () => get<{ models: ModelItem[]; running: string | null; last?: string }>("/api/models"),
  engines: () => get<{ engines: EngineItem[] }>("/api/engines"),
  hardware: () => get<Hardware>("/api/hw"),
  status: () => get<ServiceStatus>("/api/status"),
  start: async (id: string) => {
    const response = await fetch("/api/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) });
    if (!response.ok) throw new Error("模型启动请求失败");
    return response.json() as Promise<{ ok?: boolean; error?: string; hint?: string }>;
  },
  stop: async () => {
    const response = await fetch("/api/stop", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!response.ok) throw new Error("停止模型请求失败");
    return response.json() as Promise<{ ok?: boolean; error?: string; hint?: string }>;
  }
};
