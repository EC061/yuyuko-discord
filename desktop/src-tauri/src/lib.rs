mod auth_vault;
mod live_battle;
mod pickle_lite;
mod replay_results;
mod replay_scan;
mod replay_timeline;
mod wows;

use auth_vault::{ApiResponseEnvelope, AuthVault};
use serde_json::Value;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tauri_plugin_window_state::{AppHandleExt, StateFlags};
use wows::{
    auto_detect_wows_dir, inspect_wows_dir, read_arena_file_with_retry, read_replay_header_file,
    reject_unc_or_device_path, validate_replay_path, ParsedArenaInfo, ReplayWatcherState, WowsPathStatus,
};

#[derive(Default)]
struct LiveBattleTail(Arc<std::sync::Mutex<live_battle::LiveTail>>);

#[tauri::command]
async fn get_server_url(vault: State<'_, AuthVault>) -> Result<String, String> {
    Ok(vault.get_server_url().await)
}

#[tauri::command]
async fn set_server_url(url: String, vault: State<'_, AuthVault>) -> Result<String, String> {
    vault.set_server_url(&url).await
}

#[tauri::command]
async fn auth_login_email(
    email: String,
    password: String,
    vault: State<'_, AuthVault>,
) -> Result<ApiResponseEnvelope, String> {
    vault.login_email(&email, &password).await
}

#[tauri::command]
async fn auth_restore_session(vault: State<'_, AuthVault>) -> Result<Option<Value>, String> {
    vault.restore_session().await
}

#[tauri::command]
async fn auth_logout(vault: State<'_, AuthVault>) -> Result<(), String> {
    vault.clear_tokens().await;
    Ok(())
}

#[tauri::command]
async fn auth_discord_oauth(purpose: String, vault: State<'_, AuthVault>) -> Result<Value, String> {
    vault.run_discord_oauth(&purpose).await
}

#[tauri::command]
async fn auth_wg_openid(realm: String, vault: State<'_, AuthVault>) -> Result<Value, String> {
    vault.run_wg_openid(&realm).await
}

#[tauri::command]
async fn api_request(
    method: String,
    path: String,
    body: Option<Value>,
    require_auth: Option<bool>,
    vault: State<'_, AuthVault>,
) -> Result<ApiResponseEnvelope, String> {
    vault
        .api_request(&method, &path, body, require_auth.unwrap_or(true))
        .await
}

#[tauri::command]
async fn detect_wows_path() -> Result<WowsPathStatus, String> {
    tokio::task::spawn_blocking(auto_detect_wows_dir)
        .await
        .map_err(|e| format!("Task join failed: {e}"))
}

#[tauri::command]
async fn validate_wows_path(path: String) -> Result<WowsPathStatus, String> {
    tokio::task::spawn_blocking(move || inspect_wows_dir(&PathBuf::from(path), "manual"))
        .await
        .map_err(|e| format!("Task join failed: {e}"))
}

#[tauri::command]
fn stop_wows_watcher(watcher: State<'_, ReplayWatcherState>) {
    watcher.stop_watching();
}

#[tauri::command]
async fn start_wows_watcher(
    app: AppHandle,
    game_dir: String,
    watcher: State<'_, ReplayWatcherState>,
) -> Result<Option<ParsedArenaInfo>, String> {
    let dir = PathBuf::from(game_dir);
    let state = watcher.inner().clone();
    tokio::task::spawn_blocking(move || state.start_watching(app, dir))
        .await
        .map_err(|e| format!("Task join failed: {e}"))?
}

#[tauri::command]
async fn read_current_arena(game_dir: String) -> Result<Option<ParsedArenaInfo>, String> {
    reject_unc_or_device_path(&game_dir)?;
    tokio::task::spawn_blocking(move || {
        let dir = PathBuf::from(&game_dir);
        if !inspect_wows_dir(&dir, "arena").valid {
            return Err("Selected folder is not a valid World of Warships installation directory".to_string());
        }
        let replays_dir = dir.join("replays");
        if let Some(p) = wows::find_existing_arena_info(&replays_dir) {
            return read_arena_file_with_retry(&p).map(Some);
        }
        Ok(None)
    })
    .await
    .map_err(|e| format!("Task join failed: {e}"))?
}

/// Live state of the battle in progress (`None` = no battle, or nothing readable yet).
#[tauri::command]
async fn read_live_battle(
    game_dir: String,
    tail: State<'_, LiveBattleTail>,
) -> Result<Option<live_battle::LiveBattle>, String> {
    reject_unc_or_device_path(&game_dir)?;
    let tail = tail.0.clone();
    tokio::task::spawn_blocking(move || {
        let dir = PathBuf::from(&game_dir);
        if !inspect_wows_dir(&dir, "live").valid {
            return Err("Selected folder is not a valid World of Warships installation directory".to_string());
        }
        let Some(arena_file) = wows::find_existing_arena_info(&dir.join("replays")) else { return Ok(None) };
        let vehicles = live_vehicles(read_arena_file_with_retry(&arena_file)?);
        let mut tail = tail.lock().unwrap_or_else(|e| e.into_inner());
        tail.poll(&arena_file.with_file_name("temp.wowsreplay"), vehicles)
    })
    .await
    .map_err(|e| format!("Task join failed: {e}"))?
}

const MINI_LABEL: &str = "mini";

/// Sent to the main window when the overlay is gone, however it was closed.
const MINI_CLOSED_EVENT: &str = "mini:closed";

/// Small always-on-top overlay. It only draws what the main window sends it.
#[tauri::command]
async fn open_mini_window(app: AppHandle) -> Result<(), String> {
    if let Some(window) = app.get_webview_window(MINI_LABEL) {
        // The main window starts from "unlocked" whenever it opens the overlay.
        return window
            .set_ignore_cursor_events(false)
            .and_then(|()| window.show())
            .map_err(|e| format!("Failed to show the overlay: {e}"));
    }
    let window = tauri::WebviewWindowBuilder::new(&app, MINI_LABEL, tauri::WebviewUrl::App("index.html?view=mini".into()))
        .title("WoWS Stats Police · Mini")
        .inner_size(280.0, 196.0)
        .min_inner_size(240.0, 180.0)
        .decorations(false)
        .maximizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        .build()
        .map_err(|e| format!("Failed to open the overlay: {e}"))?;
    // It is not in the taskbar, so a position saved on a monitor that is gone would lose it for good.
    if !center_is_on_a_monitor(&window) {
        let _ = window.center();
    }
    let generation = Arc::new(AtomicU64::new(0));
    window.on_window_event(move |event| match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) => schedule_geometry_flush(&app, MINI_LABEL, &generation),
        WindowEvent::Destroyed => {
            let _ = app.emit_to("main", MINI_CLOSED_EVENT, ());
        }
        _ => {}
    });
    Ok(())
}

fn center_is_on_a_monitor(window: &tauri::WebviewWindow) -> bool {
    let (Ok(at), Ok(size), Ok(monitors)) = (window.outer_position(), window.outer_size(), window.available_monitors()) else {
        return true;
    };
    let center = (at.x as i64 + size.width as i64 / 2, at.y as i64 + size.height as i64 / 2);
    monitors.iter().any(|m| {
        let (from, area) = (m.position(), m.size());
        (from.x as i64..from.x as i64 + area.width as i64).contains(&center.0)
            && (from.y as i64..from.y as i64 + area.height as i64).contains(&center.1)
    })
}

#[tauri::command]
async fn close_mini_window(app: AppHandle) -> Result<(), String> {
    match app.get_webview_window(MINI_LABEL) {
        Some(window) => window.close().map_err(|e| format!("Failed to close the overlay: {e}")),
        None => Ok(()),
    }
}

/// While locked, clicks go through the overlay to the game. It is unlocked from the main window.
#[tauri::command]
async fn set_mini_locked(app: AppHandle, locked: bool) -> Result<(), String> {
    match app.get_webview_window(MINI_LABEL) {
        Some(window) => {
            window.set_ignore_cursor_events(locked).map_err(|e| format!("Failed to lock the overlay: {e}"))
        }
        None => Ok(()),
    }
}

fn live_vehicles(arena: ParsedArenaInfo) -> Vec<live_battle::ArenaVehicle> {
    arena
        .vehicles
        .into_iter()
        .map(|v| live_battle::ArenaVehicle { name: v.name, ship_id: v.ship_id as i64, relation: v.relation as i64 })
        .collect()
}

#[tauri::command]
async fn parse_replay_file(file_path: String) -> Result<ParsedArenaInfo, String> {
    reject_unc_or_device_path(&file_path)?;
    tokio::task::spawn_blocking(move || read_replay_header_file(&PathBuf::from(file_path)))
        .await
        .map_err(|e| format!("Task join failed: {e}"))?
}

/// Window geometry persisted across restarts (and across silent auto-updates). Visibility is deliberately
/// excluded: the main window starts hidden and the frontend reveals it after its first render, so the
/// window never flashes at the default position or with an unpainted webview.
fn window_state_flags() -> StateFlags {
    StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED
}

/// The window-state plugin only writes geometry to disk on a clean `RunEvent::Exit`. The process often
/// ends without one: the NSIS installer force-closes a running app on a manual (re)install, Windows
/// shutdown/logoff, a crash or Task Manager. Flush shortly after the user stops moving/resizing instead,
/// so every relaunch reopens where the window last was.
const GEOMETRY_FLUSH_DELAY: Duration = Duration::from_millis(750);

/// `moved` is the label of the window that was moved or resized.
fn schedule_geometry_flush(app: &AppHandle, moved: &'static str, generation: &Arc<AtomicU64>) {
    let mine = generation.fetch_add(1, Ordering::SeqCst) + 1;
    let generation = generation.clone();
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(GEOMETRY_FLUSH_DELAY).await;
        if generation.load(Ordering::SeqCst) != mine {
            return; // superseded by a later move/resize
        }
        // Save on the main thread: the plugin holds its cache lock while querying the window, and its
        // move/resize handlers take the same lock on the main thread, so saving from here could deadlock.
        let main = app.clone();
        let _ = app.run_on_main_thread(move || {
            let Some(window) = main.get_webview_window("main") else { return };
            // Never persist the hidden pre-reveal main window, or a move that was really a minimize. (The
            // plugin keeps the last real position of other minimized windows, such as the main window
            // behind the game while the overlay is dragged into place.)
            let minimized = main.get_webview_window(moved).is_none_or(|w| w.is_minimized().unwrap_or(true));
            if !window.is_visible().unwrap_or(false) || minimized {
                return;
            }
            if let Err(e) = main.save_window_state(window_state_flags()) {
                eprintln!("Failed to persist window geometry: {e}");
            }
        });
    });
}

/// Safety net for the hidden-at-startup main window: if the frontend fails before it can reveal itself
/// (e.g. a crash during module load), show the window anyway so the app never appears to "not open".
const REVEAL_FALLBACK: Duration = Duration::from_secs(5);

/// Serialize replay decompression/parsing so concurrent invocations never stack 256 MiB buffers.
static REPLAY_PARSE_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

/// Exact end-of-battle results from a finished replay (`None` = no results packet).
/// Retries briefly because WoWS may still be flushing the file when the watcher fires.
#[tauri::command]
async fn read_replay_battle_results(file_path: String) -> Result<Option<replay_results::ReplayBattleResults>, String> {
    let path = validate_replay_path(&file_path)?;
    for attempt in 0..4 {
        let res = {
            let _guard = REPLAY_PARSE_LOCK.lock().await;
            let p = path.clone();
            tokio::task::spawn_blocking(move || replay_results::extract_from_file(&p))
                .await
                .map_err(|e| format!("Task join failed: {e}"))?
        };
        match res {
            Ok(Some(found)) => return Ok(Some(found)),
            Ok(None) | Err(_) if attempt < 3 => {
                tokio::time::sleep(std::time::Duration::from_millis(1500)).await;
            }
            other => return other,
        }
    }
    Ok(None)
}

#[tauri::command]
async fn scan_replay_for_match(
    game_dir: String,
    query: replay_scan::ReplayMatchQuery,
) -> Result<replay_scan::ReplayScanOutcome, String> {
    let dir = PathBuf::from(game_dir);
    tokio::task::spawn_blocking(move || replay_scan::scan_replay_for_match(&dir, &query))
        .await
        .map_err(|e| format!("Task join failed: {e}"))
}

#[tauri::command]
async fn inspect_replay_for_match(
    file_path: String,
    query: replay_scan::ReplayMatchQuery,
) -> Result<replay_scan::ReplayScanOutcome, String> {
    tokio::task::spawn_blocking(move || replay_scan::inspect_replay_for_match(&file_path, &query))
        .await
        .map_err(|e| format!("Task join failed: {e}"))
}

#[tauri::command]
async fn extract_replay_timeline(
    file_path: String,
) -> Result<Option<replay_timeline::CombatTimelineV1>, String> {
    let path = validate_replay_path(&file_path)?;
    tokio::task::spawn_blocking(move || replay_timeline::extract_timeline_from_file(&path))
        .await
        .map_err(|e| format!("Task join failed: {e}"))?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_window_state::Builder::new()
                .with_state_flags(window_state_flags())
                .build(),
        )
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| {
            if let Some(window) = app.get_webview_window("main") {
                let generation = Arc::new(AtomicU64::new(0));
                let handle = app.handle().clone();
                window.on_window_event(move |event| {
                    if matches!(event, WindowEvent::Moved(_) | WindowEvent::Resized(_)) {
                        schedule_geometry_flush(&handle, "main", &generation);
                    }
                    // The overlay has nothing to show without the main window, and would keep the app running.
                    if matches!(event, WindowEvent::Destroyed) {
                        if let Some(mini) = handle.get_webview_window(MINI_LABEL) {
                            let _ = mini.close();
                        }
                    }
                });
                tauri::async_runtime::spawn(async move {
                    tokio::time::sleep(REVEAL_FALLBACK).await;
                    if !window.is_visible().unwrap_or(true) {
                        let _ = window.show();
                        let _ = window.set_focus();
                    }
                });
            }
            Ok(())
        })
        .manage(AuthVault::new())
        .manage(ReplayWatcherState::default())
        .manage(LiveBattleTail::default())
        .invoke_handler(tauri::generate_handler![
            get_server_url,
            set_server_url,
            auth_login_email,
            auth_restore_session,
            auth_logout,
            auth_discord_oauth,
            auth_wg_openid,
            api_request,
            detect_wows_path,
            validate_wows_path,
            start_wows_watcher,
            stop_wows_watcher,
            read_current_arena,
            read_live_battle,
            open_mini_window,
            close_mini_window,
            set_mini_locked,
            parse_replay_file,
            read_replay_battle_results,
            scan_replay_for_match,
            inspect_replay_for_match,
            extract_replay_timeline,
        ])
        .run(tauri::generate_context!())
        .expect("error while running WoWS Stats Police desktop client");
}
