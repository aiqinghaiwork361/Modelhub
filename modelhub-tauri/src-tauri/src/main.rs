// ModelHub Tauri 2 desktop shell. The Python runtime remains an isolated loopback service.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use std::net::{SocketAddr, TcpStream};
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{menu::{Menu, MenuItem}, tray::TrayIconBuilder, Manager, WindowEvent};

const API_PORT: u16 = 8902;
struct Backend(Mutex<Option<Child>>);
fn port_open(port:u16)->bool {
    TcpStream::connect_timeout(&SocketAddr::from(([127,0,0,1],port)),Duration::from_millis(350)).is_ok()
}
fn backend_dir(app:&tauri::AppHandle)->std::path::PathBuf {
    if let Ok(value)=std::env::var("MODELHUB_WEBUI_DIR"){return value.into();}
    if let Ok(resources)=app.path().resource_dir(){
        let bundled=resources.join("webui");
        if bundled.join("modelhub_core").join("api.py").exists(){return bundled;}
    }
    std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../webui-bundle")
}
fn pythonw_candidates(dir:&std::path::Path)->Vec<std::path::PathBuf>{
    let mut candidates=vec![dir.join("python-runtime").join("pythonw.exe"),dir.join("python-runtime").join("python.exe")];
    if let Ok(home)=std::env::var("USERPROFILE"){
        for version in ["Python312","Python313","Python311"]{
            candidates.push(std::path::PathBuf::from(&home).join("AppData\\Local\\Programs\\Python").join(version).join("pythonw.exe"));
        }
    }
    candidates.push("pythonw.exe".into());
    candidates
}
fn ensure_backend(app:&tauri::AppHandle)->Option<Child>{
    if port_open(API_PORT){return None;}
    let dir=backend_dir(app);
    let runtime=dir.join("python-runtime");
    let python=pythonw_candidates(&dir).into_iter().find(|p|p.exists()).or_else(||Some("pythonw.exe".into()))?;
    let mut cmd=Command::new(python);
    let data_dir=std::env::var("LOCALAPPDATA")
        .map(std::path::PathBuf::from)
        .map(|root|root.join("ModelHub").join("data"))
        .unwrap_or_else(|_|app.path().app_data_dir().unwrap_or_else(|_|dir.clone()).join("data"));
    if let Err(error)=std::fs::create_dir_all(&data_dir){
        eprintln!("ModelHub data directory unavailable: {error}");
    }
    cmd.args(["-m","uvicorn","modelhub_core.api:app","--host","127.0.0.1","--port","8902"])
       .current_dir(&dir)
       .env("MODELHUB_WEBUI_DIR",&dir)
       .env("MODELHUB_DATA",&data_dir)
       .env("MODELHUB_CONFIG",&data_dir);
    if runtime.exists(){cmd.env("PYTHONHOME",&runtime);}
    #[cfg(windows)] { use std::os::windows::process::CommandExt; cmd.creation_flags(0x08000000); }
    match cmd.spawn(){
        Ok(child)=>{for _ in 0..80{if port_open(API_PORT){break;}std::thread::sleep(Duration::from_millis(250));}Some(child)}
        Err(error)=>{eprintln!("ModelHub FastAPI startup failed: {error}");None}
    }
}
#[tauri::command]
fn backend_health()->bool{port_open(API_PORT)}
#[tauri::command]
fn backend_api_url()->String{format!("http://127.0.0.1:{API_PORT}")}
#[tauri::command]
fn backend_api_token()->Result<String,String>{
    let data=std::env::var("MODELHUB_DATA").map(std::path::PathBuf::from).or_else(|_|{
        std::env::var("LOCALAPPDATA").map(|v|std::path::PathBuf::from(v).join("ModelHub").join("data"))
    }).map_err(|e|e.to_string())?;
    std::fs::read_to_string(data.join("api.token")).map(|s|s.trim().to_string()).map_err(|e|e.to_string())
}
fn main(){
 tauri::Builder::default()
 .plugin(tauri_plugin_updater::Builder::new().build())
 .plugin(tauri_plugin_process::init())
 .plugin(tauri_plugin_single_instance::init(|app,_,_|{if let Some(w)=app.get_webview_window("main"){let _=w.show();let _=w.set_focus();}}))
 .invoke_handler(tauri::generate_handler![backend_health,backend_api_url,backend_api_token])
 .setup(|app|{
    let child=ensure_backend(app.handle());
    app.manage(Backend(Mutex::new(child)));
    let window=tauri::WebviewWindowBuilder::new(app,"main",tauri::WebviewUrl::App("index.html".into()))
      .title("ModelHub · 本地模型中心").inner_size(1240.0,860.0).min_inner_size(900.0,600.0).build()?;
    let open=MenuItem::with_id(app,"open","打开 ModelHub",true,None::<&str>)?;
    let quit=MenuItem::with_id(app,"quit","退出桌面版",true,None::<&str>)?;
    let menu=Menu::with_items(app,&[&open,&quit])?;
    if let Some(icon)=app.default_window_icon().cloned(){
      TrayIconBuilder::new().icon(icon).menu(&menu).tooltip("ModelHub")
       .on_menu_event(|app,event|match event.id.as_ref(){
        "open"=>if let Some(w)=app.get_webview_window("main"){let _=w.show();let _=w.set_focus();},
        "quit"=>app.exit(0),_=>{}
       }).build(app)?;
    }
    let _=window;
    Ok(())
 })
 .on_window_event(|window,event|if let WindowEvent::CloseRequested{api,..}=event{api.prevent_close();let _=window.hide();})
 .run(tauri::generate_context!()).expect("ModelHub desktop startup failed");
}
