#![windows_subsystem = "windows"]

use serde_json::Value;
use std::{
    env,
    io::Write,
    os::windows::process::CommandExt,
    path::PathBuf,
    process::{Command, Stdio},
};

fn bridge(name: &str) -> Result<Command, String> {
    let exe = env::current_exe().map_err(|e| e.to_string())?;
    let root = exe
        .parent()
        .and_then(|p| p.parent())
        .filter(|p| p.join("scripts/reader_bridge.py").is_file())
        .unwrap_or_else(|| {
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .unwrap()
                .parent()
                .unwrap()
        });
    let script = root.join("scripts").join(name);
    if !script.is_file() {
        return Err("请通过项目中的 Reader.cmd 启动".into());
    }
    let python = env::var_os("USERPROFILE")
        .map(PathBuf::from)
        .map(|p| p.join("miniconda3/python.exe"))
        .filter(|p| p.is_file())
        .unwrap_or_else(|| PathBuf::from("python.exe"));
    let mut command = Command::new(python);
    command
        .args(["-I", "-B", "-X", "utf8"])
        .arg(script)
        .current_dir(root)
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    Ok(command)
}

fn run_request(request: Value) -> Result<Value, String> {
    let mut child = bridge("reader_bridge.py")?
        .spawn()
        .map_err(|_| "无法启动本机 Python")?;
    let sent = child
        .stdin
        .take()
        .unwrap()
        .write_all(request.to_string().as_bytes());
    let output = child.wait_with_output().map_err(|_| "本地服务中断")?;
    sent.map_err(|_| "本地请求未送达")?;
    serde_json::from_slice(&output.stdout)
        .map_err(|_| "本地服务未响应，请检查 Python 和数据目录".into())
}

#[tauri::command]
async fn reader(request: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || run_request(request))
        .await
        .map_err(|e| e.to_string())?
}

// The game engine owns the capture thread, original clips and native overlay.
// Keep one process across views. Its stdin closes with this window.
#[link(name = "user32")]
extern "system" {
    fn AllowSetForegroundWindow(process_id: u32) -> i32;
}

struct Game {
    child: std::process::Child,
    input: std::process::ChildStdin,
    replies: std::sync::mpsc::Receiver<String>,
}

impl Game {
    fn launch() -> Result<Self, String> {
        use std::io::{BufRead, BufReader};
        let mut child = bridge("game_bridge.py")?.spawn()
            .map_err(|_| "无法启动听写字幕")?;
        let input = child.stdin.take().unwrap();
        let output = child.stdout.take().unwrap();
        let (tx, replies) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(output).lines().map_while(Result::ok) {
                if tx.send(line).is_err() { break; }
            }
        });
        Ok(Self { child, input, replies })
    }

    fn call(&mut self, request: Value) -> Result<Value, String> {
        if request["op"] == "settings" {
            // The host received the click, but the long-lived Qt child owns the
            // dialog. Windows may otherwise leave it behind the host window.
            // SAFETY: only the PID of our own child is passed. If Windows denies
            // activation (e.g. the user switched apps), still show the dialog.
            unsafe { AllowSetForegroundWindow(self.child.id()); }
        }
        writeln!(self.input, "{request}").map_err(|_| "听写字幕已断开")?;
        let reply = self.replies.recv_timeout(std::time::Duration::from_secs(30))
            .map_err(|_| "听写字幕未响应，请重新打开「听写字幕」")?;
        serde_json::from_str(&reply).map_err(|_| "听写字幕返回格式错误".into())
    }
}

#[tauri::command]
async fn game(request: Value) -> Result<Value, String> {
    static SERVICE: std::sync::Mutex<Option<Game>> = std::sync::Mutex::new(None);
    tauri::async_runtime::spawn_blocking(move || {
        let mut slot = SERVICE.lock().map_err(|_| "听写服务不可用")?;
        if slot.is_none() {
            if request["op"] == "poll" { return Ok(Value::Null); }
            *slot = Some(Game::launch()?);
        }
        let reply = slot.as_mut().unwrap().call(request);
        if reply.is_err() {
            if let Some(mut service) = slot.take() {
                let _ = service.child.kill();
                let _ = service.child.wait();
            }
        }
        reply
    }).await.map_err(|_| "听写服务中断")?
}

#[tauri::command]
fn start_page() -> String {
    for arg in env::args().skip(1) {
        match arg.as_str() {
            "--study" => return "words".into(),
            "--game" => return "game".into(),
            "--reader" => return "reader".into(),
            _ => {}
        }
    }
    "home".into()
}

// A launch shortcut signals only one of these fixed destinations. No port,
// command-line forwarding or user data is shared between processes.
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::io::RawHandle;
const ERROR_ALREADY_EXISTS: u32 = 183;
const INFINITE: u32 = u32::MAX;
#[link(name = "kernel32")]
extern "system" {
    fn CreateEventW(attrs: *const std::ffi::c_void, manual: i32, initial: i32, name: *const u16) -> RawHandle;
    fn GetLastError() -> u32;
    fn SetEvent(handle: RawHandle) -> i32;
    fn WaitForMultipleObjects(count: u32, events: *const RawHandle, all: i32, ms: u32) -> u32;
}
const DESTINATIONS: [&str; 4] = ["home","reader","game","words"];

fn launch_events() -> std::io::Result<Option<Vec<OwnedHandle>>> {
    use std::hash::{Hash, Hasher, DefaultHasher};
    let mut hash = DefaultHasher::new();
    env::current_exe()?.to_string_lossy().to_lowercase().hash(&mut hash);
    let mut handles = Vec::new();
    let mut existing = false;
    for page in DESTINATIONS {
        let name: Vec<u16> = format!("Local\\Tingye-{:x}-{page}\0",hash.finish()).encode_utf16().collect();
        // SAFETY: name is NUL terminated. Each successful call returns a new
        // handle reference, owned here until the listening thread exits.
        unsafe {
            let raw = CreateEventW(std::ptr::null(), 0, 0, name.as_ptr());
            if raw.is_null() { return Err(std::io::Error::last_os_error()); }
            if page == "home" { existing = GetLastError() == ERROR_ALREADY_EXISTS; }
            handles.push(OwnedHandle::from_raw_handle(raw));
        }
    }
    if existing {
        let index = DESTINATIONS.iter().position(|p| *p == start_page()).unwrap_or(0);
        // SAFETY: the event is held by handles for this call.
        if unsafe { SetEvent(handles[index].as_raw_handle()) } != 0 {
            return Ok(None);
        }
    }
    Ok(Some(handles))
}

#[tauri::command]
fn navigation_ready(window: tauri::WebviewWindow, events: tauri::State<'_, std::sync::Mutex<Vec<OwnedHandle>>>) {
    let handles = std::mem::take(&mut *events.lock().unwrap());
    if handles.is_empty() { return; }
    std::thread::spawn(move || {
        let raw: Vec<_> = handles.iter().map(|h| h.as_raw_handle()).collect();
        loop {
            // SAFETY: handles stays alive throughout every wait, which returns
            // a zero-based event index or an out-of-range failure code.
            let i = unsafe { WaitForMultipleObjects(raw.len() as u32, raw.as_ptr(), 0, INFINITE) };
            let Some(page) = DESTINATIONS.get(i as usize) else { break; };
            let _ = window.unminimize();
            let _ = window.set_focus();
            if *page != "home" {
                let _ = window.eval(format!("window.dispatchEvent(new CustomEvent('tingye-open',{{detail:'{page}'}}))"));
            }
        }
    });
}

fn main() {
    let events = match launch_events() {
        Ok(None) => return,
        Ok(Some(handles)) => handles,
        Err(_) => vec![],
    };
    tauri::Builder::default()
        .manage(std::sync::Mutex::new(events))
        .invoke_handler(tauri::generate_handler![reader, game, start_page, navigation_ready])
        .run(tauri::generate_context!())
        .expect("Tingye failed to start");
}
