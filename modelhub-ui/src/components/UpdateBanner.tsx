import { useCallback, useEffect, useRef, useState } from "react";

// ModelHub 自动更新：启动延迟 10s 查 GitHub Releases latest.json（Tauri updater 验签）。
// 非 Tauri 环境（浏览器调试）直接跳过。跳过版本存 localStorage。
type Phase = "idle" | "available" | "downloading" | "installing" | "error";
const SKIP_KEY = "modelhub.skipVersion";
export const APP_VERSION = "0.9.0-beta.1";

export default function UpdateBanner() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [version, setVersion] = useState("");
  const [notes, setNotes] = useState("");
  const [pct, setPct] = useState(0);
  const [err, setErr] = useState("");
  const updateRef = useRef<any>(null);

  const check = useCallback(async (manual = false) => {
    if (!(window as any).__TAURI_INTERNALS__) { if (manual) setErr("浏览器模式不支持自动更新，请用桌面版检查。"); return; }
    try {
      const { check: checkUpdate } = await import("@tauri-apps/plugin-updater");
      const u = await checkUpdate();
      if (!u) { if (manual) setErr(`已是最新版本 v${APP_VERSION}。`); return; }
      if (!manual && localStorage.getItem(SKIP_KEY) === u.version) return;
      updateRef.current = u; setVersion(u.version); setNotes(u.body || ""); setPhase("available");
    } catch (e) { if (manual) setErr(e instanceof Error ? e.message : "检查更新失败"); }
  }, []);

  useEffect(() => {
    const t = window.setTimeout(() => void check(false), 10000);
    const onManual = () => void check(true);
    window.addEventListener("modelhub:check-update", onManual);
    return () => { window.clearTimeout(t); window.removeEventListener("modelhub:check-update", onManual); };
  }, [check]);

  const install = async () => {
    const u = updateRef.current; if (!u) return;
    setPhase("downloading"); setPct(0);
    let done = 0, total = 0;
    try {
      await u.downloadAndInstall((e: any) => {
        if (e.event === "Started") total = e.data.contentLength || 0;
        if (e.event === "Progress") { done += e.data.chunkLength; if (total) setPct(Math.min(99, Math.round(done / total * 100))); }
        if (e.event === "Finished") { setPct(100); setPhase("installing"); }
      });
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    } catch (e) { setPhase("error"); setErr(e instanceof Error ? e.message : "更新失败"); }
  };

  if (phase === "idle" && !err) return null;
  return (
    <div className="service-banner" role="status" style={{ alignItems: "flex-start" }}>
      <div className="banner-copy">
        {phase === "available" && <><strong>发现新版本 v{version}</strong><span>{notes || "建议更新到最新版。"}</span></>}
        {phase === "downloading" && <><strong>正在下载更新 v{version}… {pct}%</strong><span>下载完成会自动验签并安装，数据与模型不受影响。</span></>}
        {phase === "installing" && <><strong>正在安装 v{version}…</strong><span>安装后自动重启。</span></>}
        {(phase === "error" || (phase === "idle" && err)) && <><strong>更新检查</strong><span>{err}</span></>}
      </div>
      {phase === "available" && <>
        <button className="primary-button" onClick={() => void install()}>立即更新</button>
        <button className="small-action" onClick={() => setPhase("idle")}>稍后提醒</button>
        <button className="small-action" onClick={() => { localStorage.setItem(SKIP_KEY, version); setPhase("idle"); }}>跳过此版</button>
      </>}
      {(phase === "error" || (phase === "idle" && err)) && <button className="small-action" onClick={() => { setErr(""); setPhase("idle"); }}>关闭</button>}
    </div>
  );
}
