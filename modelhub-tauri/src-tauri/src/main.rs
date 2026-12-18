// ModelHub 桌面壳（Tauri 2）：Rust 后端管进程，前端复用现有 Web UI。
// 职责：确保本地后端（pythonw app.py，无黑窗）在 8901 运行 -> WebView 打开它。
// 引擎矩阵 / 分层规划 / 注册表逻辑都在 Web 后端（engines.json / models.json），
// 桌面壳只做：单实例、托盘、后端拉起与健康检查、关窗最小化到托盘。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpStream;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Manager, WindowEvent,
};

const WEB_PORT: u16 = 8901;

struct Backend(Mutex<Option<Child>>);

fn port_open(port: u16) -> bool {
    TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_millis(400)).is_ok()
}

/// 后端目录：优先环境变量，其次 exe 同级 webui/，最后开发期相对路径。
fn backend_dir(app: &tauri::AppHandle) -> std::path::PathBuf {
    if let Ok(d) = std::env::var("MODELHUB_WEBUI_DIR") {
        return d.into();
    }
    if let Ok(res) = app.path().resource_dir() {
        let bundled = res.join("webui");
        if bundled.join("app.py").exists() {
            return bundled;
        }
    }
    std::path::PathBuf::from(r"D:\ModelHub\webui")
}

/// 用 pythonw 拉起后端：无控制台黑窗（用户明确要求）。
fn ensure_backend(app: &tauri::AppHandle) -> Option<Child> {
    if port_open(WEB_PORT) {
        return None; // 已有 Web 版在跑，直接复用
    }
    let dir = backend_dir(app);
    // pythonw 常不在 PATH（9850 实测）：依次试 PATH、用户级 Python 安装目录
    let mut candidates = Vec::new();
    if let Ok(home) = std::env::var("USERPROFILE") {
        for v in ["Python313", "Python312", "Python311", "Python310"] {
            candidates.push(
                std::path::PathBuf::from(&home)
                    .join("AppData\\Local\\Programs\\Python")
                    .join(v)
                    .join("pythonw.exe"),
            );
        }
    }
    candidates.push(std::path::PathBuf::from("pythonw"));
    let pythonw = candidates
        .into_iter()
        .find(|p| p.components().count() == 1 || p.exists())
        .unwrap();
    let mut cmd = Command::new(pythonw);
    cmd.arg(dir.join("app.py"))
        .current_dir(&dir)
        .env("MODELHUB_PORT", WEB_PORT.to_string());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    match cmd.spawn() {
        Ok(child) => {
            for _ in 0..40 {
                if port_open(WEB_PORT) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(250));
            }
            Some(child)
        }
        Err(e) => {
            eprintln!("ModelHub 后端启动失败: {e}（检查 pythonw 是否在 PATH、{} 是否存在）", dir.display());
            None
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.eval("location.reload()");
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .setup(|app| {
            let child = ensure_backend(app.handle());
            app.manage(Backend(Mutex::new(child)));

            // WebView 直接打开本地 Web UI（同一套界面，token/功能不重复维护）
            let url: tauri::Url = format!("http://127.0.0.1:{WEB_PORT}/").parse().unwrap();
            tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::External(url))
                .title("ModelHub · 本地模型中心")
                .inner_size(1240.0, 860.0)
                .min_inner_size(900.0, 600.0)
                .build()?;

            // 托盘：打开 / 退出（退出只关桌面壳，不停模型、不停 Hermes 网关）
            let open = MenuItem::with_id(app, "open", "打开 ModelHub", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出桌面版", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            let tray_icon = app
                .default_window_icon()
                .cloned()
                .expect("ModelHub 图标缺失");
            TrayIconBuilder::new()
                .icon(tray_icon)
                .menu(&menu)
                .tooltip("ModelHub")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.eval("location.reload()");
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            // 关窗 = 最小化到托盘，后端与模型继续跑
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("ModelHub 桌面版启动失败");
}
