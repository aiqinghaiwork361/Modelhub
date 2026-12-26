import { useEffect, useMemo, useState } from "react";
import { ArrowUpToLine, Plus, Save, Settings as SettingsIcon, Trash2 } from "lucide-react";
import { api, type EngineItem, type VramSettings } from "../api";

type SettingsPanelProps = {
  settings: Record<string, any>;
  engines: EngineItem[];
  onNotice: (message: string) => void;
  onSaved: () => Promise<void> | void;
};

// 后端 engine_paths 的键是引擎 id（services/settings.py：{引擎id: 路径}，
// 默认值由 engines.json 的 path 生成）。引擎列表没加载出来时用这份兜底，
// 保证设置页始终能改路径；settings 里多出来的键也会补进列表。
const FALLBACK_ENGINES: { id: string; name: string }[] = [
  { id: "basalt", name: "Basalt" },
  { id: "strata", name: "Strata" },
  { id: "llama.cpp", name: "llama.cpp" },
  { id: "magnitude", name: "Magnitude（Mac 远程）" },
  { id: "comfyui", name: "ComfyUI（画图/视频）" },
];

const MAX_MODEL_DIRS = 16; // 与后端 MAX_MODEL_DIRS 一致

// 显存预算预设与后端 services/vram_plan.py 的 PRESET_RESERVE_MB 一致。
const VRAM_PRESETS: { id: VramSettings["preset"]; label: string; reserveMb: number | null }[] = [
  { id: "max", label: "拉满（留 200MB，其余全给模型）", reserveMb: 200 },
  { id: "balanced", label: "均衡（留 1GB）", reserveMb: 1024 },
  { id: "safe", label: "安全（留 2GB）", reserveMb: 2048 },
  { id: "manual", label: "手动", reserveMb: null },
  { id: "off", label: "关闭（不改启动参数）", reserveMb: null },
];

function initialVram(settings: Record<string, any>): VramSettings {
  const raw = settings.vram && typeof settings.vram === "object" ? settings.vram : {};
  const preset = VRAM_PRESETS.some((p) => p.id === raw.preset) ? raw.preset : "max";
  const reserve = Number(raw.reserve_mb);
  const budget = Number(raw.budget_mb);
  return {
    preset,
    reserve_mb: Number.isFinite(reserve) && reserve >= 0 ? reserve : 200,
    budget_mb: Number.isFinite(budget) && budget >= 0 ? budget : 0,
  };
}

const dirKey = (path: string) => path.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();

/** 初始目录列表：model_dirs 为准，旧的 model_dir 始终排第一（与后端 model_dirs_from 一致）。 */
function initialDirs(settings: Record<string, any>): string[] {
  const raw: string[] = Array.isArray(settings.model_dirs)
    ? settings.model_dirs.filter((x: unknown): x is string => typeof x === "string" && x.trim() !== "")
    : [];
  const primary = typeof settings.model_dir === "string" ? settings.model_dir.trim() : "";
  const dirs = primary ? [primary, ...raw.filter((d) => dirKey(d) !== dirKey(primary))] : raw;
  return dirs.length ? dirs : [""];
}

function initialEnginePaths(settings: Record<string, any>): Record<string, string> {
  const paths: Record<string, string> = {};
  const raw = settings.engine_paths;
  if (raw && typeof raw === "object") {
    for (const [key, value] of Object.entries(raw)) {
      if (typeof value === "string") paths[key] = value;
    }
  }
  return paths;
}

export default function SettingsPanel({ settings, engines, onNotice, onSaved }: SettingsPanelProps) {
  const [ctx, setCtx] = useState("131072");
  const [temperature, setTemperature] = useState("0.7");
  const [apiPort, setApiPort] = useState("8080");
  const [gatewayPort, setGatewayPort] = useState("3425");
  const [dirs, setDirs] = useState<string[]>([""]);
  const [enginePaths, setEnginePaths] = useState<Record<string, string>>({});
  const [loadedEnginePaths, setLoadedEnginePaths] = useState<Record<string, string>>({});
  const [workDir, setWorkDir] = useState("");
  const [hfMirror, setHfMirror] = useState("");
  const [hfToken, setHfToken] = useState("");
  const [vramPreset, setVramPreset] = useState<VramSettings["preset"]>("max");
  const [vramReserve, setVramReserve] = useState("200");
  const [vramBudget, setVramBudget] = useState("0");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  // settings 从后端回来（首次加载 / 保存后刷新）时同步表单到后端规范化后的值。
  useEffect(() => {
    setCtx(String(settings.ctx ?? 131072));
    setTemperature(String(settings.temperature ?? 0.7));
    setApiPort(String(settings.api_port ?? 8080));
    setGatewayPort(String(settings.gateway_port ?? 3425));
    setDirs(initialDirs(settings));
    const paths = initialEnginePaths(settings);
    setEnginePaths(paths);
    setLoadedEnginePaths(paths);
    setWorkDir(typeof settings.work_dir === "string" ? settings.work_dir : "");
    setHfMirror(typeof settings.hf_mirror === "string" ? settings.hf_mirror : "");
    setHfToken("");
    const vram = initialVram(settings);
    setVramPreset(vram.preset);
    setVramReserve(String(vram.reserve_mb));
    setVramBudget(String(vram.budget_mb));
  }, [settings]);

  const engineRows = useMemo(() => {
    const rows = (engines.length ? engines : FALLBACK_ENGINES).map((e) => ({ id: e.id, name: e.name }));
    const known = new Set(rows.map((r) => r.id));
    for (const id of Object.keys(enginePaths)) {
      if (!known.has(id)) rows.push({ id, name: id });
    }
    return rows;
  }, [engines, enginePaths]);

  const presetReserve = VRAM_PRESETS.find((p) => p.id === vramPreset)?.reserveMb ?? null;
  const shownReserve = presetReserve !== null ? String(presetReserve) : vramReserve;

  const updateDir = (index: number, value: string) =>
    setDirs((prev) => prev.map((d, i) => (i === index ? value : d)));
  const addDir = () => setDirs((prev) => (prev.length >= MAX_MODEL_DIRS ? prev : [...prev, ""]));
  const removeDir = (index: number) =>
    setDirs((prev) => (prev.length <= 1 ? [""] : prev.filter((_, i) => i !== index)));
  const makePrimary = (index: number) =>
    setDirs((prev) => [prev[index], ...prev.filter((_, i) => i !== index)]);

  const save = async () => {
    const numbers = {
      ctx: Number(ctx),
      temperature: Number(temperature),
      api_port: Number(apiPort),
      gateway_port: Number(gatewayPort),
    };
    if (Object.values(numbers).some((n) => !Number.isFinite(n))) {
      setMessage({ kind: "error", text: "上下文、温度和端口要填数字，改好再保存。" });
      return;
    }
    const vram: VramSettings = {
      preset: vramPreset,
      reserve_mb: presetReserve !== null ? presetReserve : Number(vramReserve),
      budget_mb: Number(vramBudget),
    };
    if (!Number.isFinite(vram.reserve_mb) || vram.reserve_mb < 0 || vram.reserve_mb > 8192
        || !Number.isFinite(vram.budget_mb) || vram.budget_mb < 0 || vram.budget_mb > 262144) {
      setMessage({ kind: "error", text: "显存保留量填 0–8192MB、预算上限填 0–262144MB（0 表示自动）。" });
      return;
    }
    // 去空、去重（忽略斜杠方向与大小写，与后端 normalize_model_dirs 一致），第一项即主目录。
    const cleanDirs: string[] = [];
    const seen = new Set<string>();
    for (const dir of dirs) {
      const trimmed = dir.trim();
      if (!trimmed || seen.has(dirKey(trimmed))) continue;
      seen.add(dirKey(trimmed));
      cleanDirs.push(trimmed);
      if (cleanDirs.length >= MAX_MODEL_DIRS) break;
    }
    // engine_paths 后端是合并写入：只提交改过的项，留空表示清除该引擎路径；
    // 没改过的默认路径不回写，避免设置未加载时把后端默认值清掉。
    const changedEnginePaths: Record<string, string> = {};
    for (const [id, value] of Object.entries(enginePaths)) {
      if (value.trim() !== (loadedEnginePaths[id] ?? "")) changedEnginePaths[id] = value.trim();
    }
    const payload: Record<string, unknown> = {
      ...numbers,
      model_dirs: cleanDirs,
      model_dir: cleanDirs[0] ?? "",
      work_dir: workDir.trim(),
      hf_mirror: hfMirror.trim(),
      vram,
    };
    if (Object.keys(changedEnginePaths).length) payload.engine_paths = changedEnginePaths;
    if (hfToken) payload.hf_token = hfToken;

    setSaving(true);
    setMessage(null);
    try {
      const result = await api.saveSettings(payload);
      if (result?.ok === false) throw new Error(result.error || result.hint || "保存失败");
      onNotice("");
      setLoadedEnginePaths((prev) => ({ ...prev, ...changedEnginePaths }));
      const engineNote = Object.keys(changedEnginePaths).length
        ? `，引擎路径更新 ${Object.keys(changedEnginePaths).length} 项`
        : "";
      setMessage({
        kind: "success",
        text: `设置已保存并同步 SQLite：模型目录 ${cleanDirs.length} 个，主目录 ${cleanDirs[0] || "（未设置）"}${engineNote}，显存预算 ${VRAM_PRESETS.find((p) => p.id === vram.preset)?.label ?? vram.preset}。`,
      });
      await onSaved();
    } catch (e) {
      setMessage({ kind: "error", text: e instanceof Error ? e.message : "保存失败" });
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">PREFERENCES</div>
          <h1><SettingsIcon size={24} />设置</h1>
          <p>保留旧版配置兼容副本，敏感密钥只写不回显。</p>
        </div>
      </div>

      <section className="panel">
        <h2>推理与存储设置</h2>
        <div className="settings-grid">
          <div className="settings-field">
            <label htmlFor="cfg-ctx">上下文</label>
            <input className="settings-input" type="number" id="cfg-ctx" value={ctx} onChange={(e) => setCtx(e.target.value)} />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-temp">温度</label>
            <input className="settings-input" type="number" step="0.1" id="cfg-temp" value={temperature} onChange={(e) => setTemperature(e.target.value)} />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-api">模型 API 端口</label>
            <input className="settings-input" type="number" id="cfg-api" value={apiPort} onChange={(e) => setApiPort(e.target.value)} />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-gateway">网关端口</label>
            <input className="settings-input" type="number" id="cfg-gateway" value={gatewayPort} onChange={(e) => setGatewayPort(e.target.value)} />
          </div>
          <div className="settings-field wide">
            <label htmlFor="cfg-workdir">Agent 工作目录</label>
            <input className="settings-input" id="cfg-workdir" value={workDir} placeholder="工具仅在此目录内读写" onChange={(e) => setWorkDir(e.target.value)} />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-mirror">HF 镜像</label>
            <input className="settings-input" id="cfg-mirror" value={hfMirror} onChange={(e) => setHfMirror(e.target.value)} />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-token">HF Token（可选）</label>
            <input
              className="settings-input"
              type="password"
              id="cfg-token"
              value={hfToken}
              placeholder={settings.hf_token_set ? "已配置，留空不修改" : "留空表示不设置"}
              onChange={(e) => setHfToken(e.target.value)}
            />
          </div>
        </div>
      </section>

      <section className="panel">
        <h2>模型目录</h2>
        <p>可以填多个目录，模型库会扫描全部目录。第一项是主目录（下载落盘位置），保存时同步写入 <code>model_dir</code>。</p>
        <div className="dir-list">
          {dirs.map((dir, index) => (
            <div className="dir-row" key={index}>
              <span className={index === 0 ? "dir-badge primary" : "dir-badge"}>
                {index === 0 ? "主目录" : `目录 ${index + 1}`}
              </span>
              <input
                className="settings-input"
                id={index === 0 ? "cfg-dir" : `cfg-dir-${index}`}
                aria-label={index === 0 ? "主模型目录" : `模型目录 ${index + 1}`}
                placeholder={index === 0 ? "C:\\ModelHub\\model" : "例如 E:\\AI-Models"}
                value={dir}
                onChange={(e) => updateDir(index, e.target.value)}
              />
              {index > 0 && (
                <button type="button" className="small-action" onClick={() => makePrimary(index)}>
                  <ArrowUpToLine size={13} />设为主目录
                </button>
              )}
              <button
                type="button"
                className="small-action"
                aria-label={`删除目录 ${index + 1}`}
                title="删除这一行"
                onClick={() => removeDir(index)}
              >
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>
        <div className="dir-actions">
          <button type="button" className="small-action" disabled={dirs.length >= MAX_MODEL_DIRS} onClick={addDir}>
            <Plus size={14} />添加目录
          </button>
          <span className="settings-hint" style={{ margin: 0 }}>
            最多 {MAX_MODEL_DIRS} 个；空行和重复目录保存时自动去掉。
          </span>
        </div>
      </section>

      <section className="panel">
        <h2>引擎路径</h2>
        <p>每个引擎的安装目录（或可执行文件路径）。只保存改过的项，留空保存表示清除该引擎的路径配置。</p>
        <div className="engine-path-list">
          {engineRows.map((engine) => (
            <div className="engine-path-row" key={engine.id}>
              <label htmlFor={`cfg-engine-${engine.id}`}>
                <strong>{engine.name}</strong>
                <span>{engine.id}</span>
              </label>
              <input
                className="settings-input"
                id={`cfg-engine-${engine.id}`}
                placeholder="引擎所在目录，留空表示未配置"
                value={enginePaths[engine.id] ?? ""}
                onChange={(e) => setEnginePaths((prev) => ({ ...prev, [engine.id]: e.target.value }))}
              />
            </div>
          ))}
        </div>
      </section>

      <section className="panel">
        <h2>显存预算</h2>
        <p>启动 llama.cpp 模型时按预算自动算 offload 层数（<code>-ngl</code>，MoE 模型加 <code>--n-cpu-moe</code>），
          其余权重放内存。运行开销与 KV cache 都计入预算内，所以「拉满」是总占用贴到总显存减 200MB。
          Basalt / Strata 有自己的分层策略，不改它们的参数。</p>
        <div className="settings-grid">
          <div className="settings-field">
            <label htmlFor="cfg-vram-preset">预设</label>
            <select
              className="settings-input"
              id="cfg-vram-preset"
              value={vramPreset}
              onChange={(e) => setVramPreset(e.target.value as VramSettings["preset"])}
            >
              {VRAM_PRESETS.map((preset) => (
                <option key={preset.id} value={preset.id}>{preset.label}</option>
              ))}
            </select>
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-vram-reserve">保留显存（MB）</label>
            <input
              className="settings-input"
              type="number"
              id="cfg-vram-reserve"
              min={0}
              max={8192}
              value={shownReserve}
              disabled={presetReserve !== null}
              onChange={(e) => setVramReserve(e.target.value)}
            />
          </div>
          <div className="settings-field">
            <label htmlFor="cfg-vram-budget">预算上限（MB，手动档生效，0=自动）</label>
            <input
              className="settings-input"
              type="number"
              id="cfg-vram-budget"
              min={0}
              max={262144}
              value={vramBudget}
              disabled={vramPreset !== "manual"}
              onChange={(e) => setVramBudget(e.target.value)}
            />
          </div>
        </div>
        <p className="settings-hint">
          {vramPreset === "off"
            ? "已关闭：启动命令不带自动 -ngl，用引擎默认分层。"
            : `模型可用显存 = 总显存 − ${shownReserve}MB${vramPreset === "manual" && Number(vramBudget) > 0 ? `，且不超过 ${vramBudget}MB` : ""}；改完保存，下次启动/刷新命令时生效。`}
        </p>
      </section>

      <div className="settings-actions">
        <button type="button" className="primary-button" disabled={saving} onClick={() => void save()}>
          <Save size={15} />{saving ? "保存中…" : "保存设置"}
        </button>
        {message && (
          <div className={message.kind === "error" ? "save-message error" : "save-message"} role="status">
            {message.text}
          </div>
        )}
      </div>
    </>
  );
}
