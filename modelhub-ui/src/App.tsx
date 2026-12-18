import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, Boxes, Cpu, Download, Gauge, HardDrive, LayoutDashboard,
  MessageSquare, Network, Settings, Sparkles, Workflow, ChevronDown,
  Search, Bell, Plus, MoreHorizontal, CircleHelp, RefreshCw, Power,
  Server, AlertCircle
} from "lucide-react";
import { api, type EngineItem, type Hardware, type ModelItem, type ServiceStatus } from "./api";

type Section = "overview" | "models" | "engines" | "downloads" | "chat" | "agents" | "workflows" | "api" | "settings";
const navigation: { id: Section; label: string; icon: typeof LayoutDashboard; group: string }[] = [
  { id: "overview", label: "工作台", icon: LayoutDashboard, group: "工作空间" },
  { id: "models", label: "模型库", icon: Boxes, group: "工作空间" },
  { id: "engines", label: "推理引擎", icon: Cpu, group: "工作空间" },
  { id: "downloads", label: "下载任务", icon: Download, group: "工作空间" },
  { id: "chat", label: "对话", icon: MessageSquare, group: "创作与自动化" },
  { id: "agents", label: "Agent 与技能", icon: Sparkles, group: "创作与自动化" },
  { id: "workflows", label: "工作流", icon: Workflow, group: "创作与自动化" },
  { id: "api", label: "API 与集成", icon: Network, group: "系统" },
  { id: "settings", label: "设置", icon: Settings, group: "系统" }
];
const fmt = (n?: number | null, suffix = "") => n == null ? "—" : `${Number(n.toFixed(1))}${suffix}`;
function App() {
  const [section, setSection] = useState<Section>("overview");
  const [models, setModels] = useState<ModelItem[]>([]);
  const [engines, setEngines] = useState<EngineItem[]>([]);
  const [hw, setHw] = useState<Hardware>({});
  const [status, setStatus] = useState<ServiceStatus>({});
  const [connected, setConnected] = useState(false);
  const [lastCheck, setLastCheck] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const current = navigation.find(item => item.id === section)!;
  const PageIcon = current.icon;
  const refresh = useCallback(async () => {
    try {
      const [m, e, h, s] = await Promise.all([api.models(), api.engines(), api.hardware(), api.status()]);
      setModels(m.models || []); setEngines(e.engines || []); setHw(h); setStatus(s);
      setConnected(true); setError(""); setLastCheck(new Date().toLocaleTimeString());
    } catch (err) {
      setConnected(false); setModels([]); setEngines([]); setHw({}); setStatus({});
      setError(err instanceof Error ? err.message : "无法连接 ModelHub 本地服务");
    }
  }, []);
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 4000); return () => window.clearInterval(timer); }, [refresh]);
  const runningModel = useMemo(() => models.find(m => m.id === status.running) || models.find(m => m.id === status.external?.id), [models, status]);
  const runModel = async (id: string) => {
    setBusy(id); setNotice("");
    try {
      const result = await api.start(id);
      if (result.ok === false) throw new Error(result.error || result.hint || "模型启动失败");
      setNotice("启动请求已提交，正在等待引擎就绪。"); await refresh();
    } catch (err) { setNotice(err instanceof Error ? err.message : "启动失败"); }
    finally { setBusy(""); }
  };
  const stopModel = async () => {
    setBusy("stop"); setNotice("");
    try {
      const result = await api.stop();
      if (result.ok === false) throw new Error(result.error || result.hint || "停止请求失败");
      setNotice("停止请求已提交。"); await refresh();
    } catch (err) { setNotice(err instanceof Error ? err.message : "停止失败"); }
    finally { setBusy(""); }
  };
  const resourceCards = [
    { label: "GPU 显存", value: hw.vram_used == null || hw.vram_total == null ? "—" : `${fmt(hw.vram_used)} / ${fmt(hw.vram_total)}`, unit: "MiB", icon: Gauge, foot: hw.gpu || "未检测到 GPU" },
    { label: "GPU 利用率", value: fmt(hw.gpu_util), unit: "%", icon: Activity, foot: hw.temp == null ? "温度暂无数据" : `温度 ${fmt(hw.temp, "°C")}` },
    { label: "系统内存", value: fmt(hw.ram_free), unit: "GiB 空闲", icon: Cpu, foot: hw.ram_total == null ? "等待硬件检测" : `共 ${fmt(hw.ram_total)} GiB` },
    { label: "磁盘可用", value: fmt(hw.d_free), unit: "GiB", icon: HardDrive, foot: "系统报告的可用空间" }
  ];
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">M</div><div><div className="brand-name">ModelHub</div><div className="brand-caption">LOCAL AI WORKSTATION</div></div></div>
      <button className="workspace-switch"><span className="workspace-dot" />个人工作站<ChevronDown size={15} /></button>
      {["工作空间", "创作与自动化", "系统"].map(group => <div className="nav-group" key={group}><div className="nav-label">{group}</div>
        {navigation.filter(item => item.group === group).map(item => { const Icon = item.icon; return <button key={item.id} className={section === item.id ? "nav-item active" : "nav-item"} onClick={() => setSection(item.id)}><Icon size={17} strokeWidth={1.8}/><span>{item.label}</span>{item.id === "models" && <span className="nav-count">{models.length || ""}</span>}</button>; })}
      </div>)}
      <div className="sidebar-bottom"><div className="connection"><span className={connected ? "status-dot online" : "status-dot idle"}/><span>{connected ? "本地服务已连接" : "本地服务未连接"}</span><span className="connection-port">8901</span></div><button className="profile"><div className="avatar">MH</div><div className="profile-copy"><strong>本地工作站</strong><span>桌面环境</span></div><MoreHorizontal size={17}/></button></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumbs"><span>ModelHub</span><span className="slash">/</span><strong>{current.label}</strong></div><div className="top-actions"><div className="search-box"><Search size={15}/><span>搜索模型、功能或操作</span><kbd>⌘ K</kbd></div><button className="icon-button" aria-label="通知"><Bell size={17}/></button><button className="icon-button" aria-label="帮助"><CircleHelp size={17}/></button></div></header>
      <div className="page-content">
        {error && <div className="service-banner error-banner"><AlertCircle size={18}/><div className="banner-copy"><strong>无法连接旧版本地服务</strong><span>{error}。请先启动 modelhub-webui/app.py（端口 8901），再刷新。</span></div><button className="text-button" onClick={() => void refresh()}><RefreshCw size={14}/> 重试</button></div>}
        {notice && <div className="notice-banner">{notice}</div>}
        {section === "overview" && <>
          <div className="page-heading"><div><div className="eyebrow">WORKSPACE OVERVIEW</div><h1>工作台</h1><p>管理本地模型、专有推理引擎与工作负载。</p></div><button className="primary-button" onClick={() => setSection("models")}><Plus size={16}/>模型库</button></div>
          <div className="service-banner"><div className="banner-icon"><Activity size={19}/></div><div className="banner-copy"><strong>{connected ? (runningModel ? `正在运行：${runningModel.name}` : status.p8080 ? "检测到模型 API 服务在线" : "ModelHub 本地服务已连接") : "等待连接本地服务"}</strong><span>{connected ? `Basalt / Strata / llama.cpp 状态来自现有引擎探测 · 最近检查 ${lastCheck}` : "连接旧版本地服务后，工作台将显示真实模型、引擎和硬件数据。"}</span></div><span className="banner-end"><span className={connected ? "status-dot online" : "status-dot idle"}/>{connected ? "已连接" : "未连接"}</span></div>
          <div className="section-title"><div><h2>资源概览</h2><p>来自本机硬件采样接口</p></div><span className="subtle-tag">{connected ? "实时轮询 · 4 秒" : "暂无采样数据"}</span></div>
          <div className="metric-grid">{resourceCards.map(m=><div className="metric-card" key={m.label}><div className="metric-top"><span>{m.label}</span><m.icon size={17}/></div><div className="metric-value">{m.value}<small>{m.unit}</small></div><div className="metric-foot"><span className="tiny-dot"/> {m.foot}</div></div>)}</div>
          <div className="content-grid">
            <section className="panel engine-panel"><div className="panel-heading"><div><h2>推理引擎</h2><p>读取现有 engines.json 并探测健康状态</p></div><button className="text-button" onClick={() => setSection("engines")}>查看全部</button></div>
              {engines.length ? engines.map(e=><div className="engine-row" key={e.id}><div className="engine-symbol"><Cpu size={18}/></div><div className="engine-copy"><strong>{e.name}</strong><span>{e.desc || e.path || e.kind || "已登记引擎"}</span></div><span className="engine-state"><i className={e.online ? "status-dot online" : "status-dot idle"}/>{e.online ? "在线" : "未就绪"}</span></div>) : <div className="empty-state compact">暂无引擎数据</div>}
            </section>
            <section className="panel quick-panel"><div className="panel-heading"><div><h2>当前运行</h2><p>不会自动停止现有模型或网关</p></div><Server size={17}/></div>
              <div className="running-card"><strong>{runningModel?.name || status.external?.model || (status.p8080 ? "外部模型服务" : "当前没有运行模型")}</strong><span>模型 API：{status.p8080 ? "在线" : "离线"} · Hermes 网关：{status.p3425 ? "在线" : "离线"}</span>{status.running && <button className="btn-danger" disabled={!!busy} onClick={() => void stopModel()}><Power size={14}/>停止由 ModelHub 管理的模型</button>}</div>
              <div className="check-row"><span className="check-number">01</span><div><strong>本地模型清单</strong><span>{models.length} 个登记项 · {models.filter(m=>m.exists).length} 个文件存在</span></div><span className="step-state">{connected ? "已读取" : "待连接"}</span></div>
              <div className="check-row"><span className="check-number">02</span><div><strong>引擎探测</strong><span>{engines.filter(e=>e.online).length} / {engines.length} 个端点在线</span></div><span className="step-state">{connected ? "已检测" : "待连接"}</span></div>
            </section>
          </div>
          <section className="panel recent-panel"><div className="panel-heading"><div><h2>常用模型</h2><p>来自现有 models.json，不复制或移动模型权重</p></div><button className="text-button" onClick={() => setSection("models")}>打开模型库</button></div>
            <div className="model-list">{models.slice(0,4).map(m=><div className="model-row" key={m.id}><div className="engine-symbol"><Boxes size={17}/></div><div className="engine-copy"><strong>{m.name}</strong><span>{m.engine} · {m.size || "大小未知"} · {m.ctx || "上下文未知"}</span></div><span className={m.exists ? "file-state good" : "file-state"}>{m.exists ? "文件可用" : "文件未找到"}</span><button className="small-action" disabled={!m.startable || !!busy || !connected} onClick={() => void runModel(m.id)}>{busy===m.id ? "提交中…" : "启动"}</button></div>)}</div>
          </section>
        </>}
        {section === "models" && <><div className="page-heading"><div><div className="eyebrow">MODEL CATALOG</div><h1><Boxes size={24}/>模型库</h1><p>读取本机模型注册表；权重文件保持原位置。</p></div><button className="primary-button" onClick={() => void refresh()}><RefreshCw size={15}/>刷新</button></div><section className="panel"><div className="panel-heading"><div><h2>已登记模型</h2><p>{models.length} 个条目</p></div></div>{models.map(m=><div className="model-row" key={m.id}><div className="engine-symbol"><Boxes size={17}/></div><div className="engine-copy"><strong>{m.name}</strong><span>{m.engine} · {m.size || "大小未知"} · {m.ctx || "上下文未知"} · {m.note || ""}</span><span className="path-text">{m.file || "未设置文件路径"}</span></div><span className={m.exists ? "file-state good" : "file-state"}>{m.exists ? "文件可用" : "文件未找到"}</span><button className="small-action" disabled={!m.startable || !!busy || !connected} onClick={() => void runModel(m.id)}>{busy===m.id ? "提交中…" : "启动"}</button></div>)}</section></>}
        {section === "engines" && <><div className="page-heading"><div><div className="eyebrow">RUNTIME MANAGER</div><h1><Cpu size={24}/>推理引擎</h1><p>优先保留 ModelHub 自有引擎的专有配置与启动参数。</p></div><button className="primary-button" onClick={() => void refresh()}><RefreshCw size={15}/>重新探测</button></div><section className="panel">{engines.map(e=><div className="model-row" key={e.id}><div className="engine-symbol"><Cpu size={18}/></div><div className="engine-copy"><strong>{e.name}</strong><span>{e.desc || e.kind || "本地推理运行时"}</span><span className="path-text">{e.path || e.health || "未配置路径"}</span></div><span className={e.online ? "file-state good" : "file-state"}>{e.online ? "在线" : "未就绪"}</span></div>)}</section></>}
        {!["overview","models","engines"].includes(section) && <div className="page-heading"><div><div className="eyebrow">MODELHUB WORKSPACE</div><h1><PageIcon size={25}/>{current.label}</h1><p>该模块将在后续阶段迁移旧版功能并接入真实服务，现阶段不会显示虚构数据。</p></div></div>}
        <footer className="page-footer"><span>MODELHUB DESKTOP</span><span>本地服务 {connected ? "已连接" : "未连接"} · {lastCheck || "尚未检测"}</span></footer>
      </div>
    </main>
  </div>;
}
export default App;
