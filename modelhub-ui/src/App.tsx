import { useState } from "react";
import {
  Activity, Boxes, Cpu, Download, Gauge, HardDrive, LayoutDashboard,
  MessageSquare, Network, Settings, ShieldCheck, Sparkles, Workflow,
  ChevronDown, Search, Bell, Plus, MoreHorizontal, CircleHelp
} from "lucide-react";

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

const engines = [
  { name: "Basalt", detail: "高性能本地推理", status: "待检测", tone: "muted" },
  { name: "Strata", detail: "专家混合模型运行时", status: "待检测", tone: "muted" },
  { name: "llama.cpp", detail: "GGUF 通用推理", status: "待检测", tone: "muted" }
];

function App() {
  const [section, setSection] = useState<Section>("overview");
  const current = navigation.find(item => item.id === section)!;
  const PageIcon = current.icon;

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark">M</div>
        <div><div className="brand-name">ModelHub</div><div className="brand-caption">LOCAL AI WORKSTATION</div></div>
      </div>
      <button className="workspace-switch"><span className="workspace-dot" />个人工作站<ChevronDown size={15} /></button>
      {["工作空间", "创作与自动化", "系统"].map(group => <div className="nav-group" key={group}>
        <div className="nav-label">{group}</div>
        {navigation.filter(item => item.group === group).map(item => {
          const Icon = item.icon;
          return <button key={item.id} className={section === item.id ? "nav-item active" : "nav-item"} onClick={() => setSection(item.id)}>
            <Icon size={17} strokeWidth={1.8} /><span>{item.label}</span>
            {item.id === "downloads" && <span className="nav-count">0</span>}
          </button>;
        })}
      </div>)}
      <div className="sidebar-bottom">
        <div className="connection"><span className="status-dot idle" /><span>本地服务待连接</span><span className="connection-port">8901</span></div>
        <button className="profile"><div className="avatar">MH</div><div className="profile-copy"><strong>本地工作站</strong><span>桌面环境</span></div><MoreHorizontal size={17} /></button>
      </div>
    </aside>

    <main className="main-area">
      <header className="topbar">
        <div className="breadcrumbs"><span>ModelHub</span><span className="slash">/</span><strong>{current.label}</strong></div>
        <div className="top-actions"><div className="search-box"><Search size={15}/><span>搜索模型、功能或操作</span><kbd>⌘ K</kbd></div><button className="icon-button" aria-label="通知"><Bell size={17}/><i /></button><button className="icon-button" aria-label="帮助"><CircleHelp size={17}/></button></div>
      </header>

      <div className="page-content">
        {section === "overview" ? <>
          <div className="page-heading"><div><div className="eyebrow">WORKSPACE OVERVIEW</div><h1>工作台</h1><p>管理本地模型、推理服务与工作负载。</p></div><button className="primary-button"><Plus size={16}/>添加模型</button></div>
          <div className="service-banner"><div className="banner-icon"><Activity size={19}/></div><div className="banner-copy"><strong>等待连接本地服务</strong><span>连接后即可查看引擎状态、硬件资源和运行任务。</span></div><span className="banner-end"><span className="status-dot idle"/>未连接</span></div>
          <div className="section-title"><div><h2>资源概览</h2><p>实时硬件状态 · 服务连接后自动更新</p></div><span className="subtle-tag">暂无采样数据</span></div>
          <div className="metric-grid">
            {[{label:"GPU 显存",value:"—",unit:"GB",icon:Gauge,foot:"等待硬件检测"},{label:"GPU 利用率",value:"—",unit:"%",icon:Activity,foot:"等待硬件检测"},{label:"系统内存",value:"—",unit:"GB",icon:Cpu,foot:"等待硬件检测"},{label:"磁盘可用",value:"—",unit:"GB",icon:HardDrive,foot:"等待硬件检测"}].map(m=><div className="metric-card" key={m.label}><div className="metric-top"><span>{m.label}</span><m.icon size={17}/></div><div className="metric-value">{m.value}<small>{m.unit}</small></div><div className="metric-foot"><span className="tiny-dot"/> {m.foot}</div></div>)}
          </div>
          <div className="content-grid">
            <section className="panel engine-panel"><div className="panel-heading"><div><h2>推理引擎</h2><p>已配置的本地运行时</p></div><button className="text-button" onClick={() => setSection("engines")}>查看全部</button></div>
              {engines.map(engine=><div className="engine-row" key={engine.name}><div className="engine-symbol"><Cpu size={18}/></div><div className="engine-copy"><strong>{engine.name}</strong><span>{engine.detail}</span></div><span className="engine-state"><i className="status-dot idle"/>{engine.status}</span></div>)}
            </section>
            <section className="panel quick-panel"><div className="panel-heading"><div><h2>快速开始</h2><p>完成工作站初始化</p></div></div>
              <div className="check-row"><span className="check-number">01</span><div><strong>检查运行环境</strong><span>检测 Python、GPU 驱动与运行时</span></div><span className="step-state">待完成</span></div>
              <div className="check-row"><span className="check-number">02</span><div><strong>配置模型目录</strong><span>指定模型文件的存储位置</span></div><span className="step-state">待完成</span></div>
              <div className="check-row"><span className="check-number">03</span><div><strong>连接推理引擎</strong><span>发现并验证本地引擎</span></div><span className="step-state">待完成</span></div>
            </section>
          </div>
          <section className="panel recent-panel"><div className="panel-heading"><div><h2>最近任务</h2><p>下载、模型启动和 Agent 执行记录</p></div><button className="text-button" onClick={() => setSection("downloads")}>任务中心</button></div><div className="empty-state"><div className="empty-icon"><Activity size={20}/></div><strong>还没有任务记录</strong><span>启动模型或添加下载任务后，进度会显示在这里。</span></div></section>
        </> : <div className="page-heading"><div><div className="eyebrow">MODELHUB WORKSPACE</div><h1><PageIcon size={25}/>{current.label}</h1><p>新版工作区正在搭建中，后续功能将逐项接入真实本地服务。</p></div></div>}
        <footer className="page-footer"><span>MODELHUB DESKTOP</span><span>新版界面预览 · 服务尚未接入</span></footer>
      </div>
    </main>
  </div>;
}

export default App;
