mod auth_vault;
mod wows;

use auth_vault::{ApiResponseEnvelope, AuthVault};
use serde_json::Value;
use std::path::PathBuf;
use tauri::{AppHandle, State};
use wows::{
    auto_detect_wows_dir, inspect_wows_dir, read_arena_file_with_retry, read_replay_header_file,
    reject_unc_or_device_path, ParsedArenaInfo, ReplayWatcherState, WowsPathStatus,
};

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

#[tauri::command]
async fn parse_replay_file(file_path: String) -> Result<ParsedArenaInfo, String> {
    reject_unc_or_device_path(&file_path)?;
    tokio::task::spawn_blocking(move || read_replay_header_file(&PathBuf::from(file_path)))
        .await
        .map_err(|e| format!("Task join failed: {e}"))?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(AuthVault::new())
        .manage(ReplayWatcherState::default())
        .invoke_handler(tauri::generate_handler![
            get_server_url,
            set_server_url,
            auth_login_email,
            auth_restore_session,
            auth_logout,
            auth_discord_oauth,
            api_request,
            detect_wows_path,
            validate_wows_path,
            start_wows_watcher,
            stop_wows_watcher,
            read_current_arena,
            parse_replay_file,
        ])
        .run(tauri::generate_context!())
        .expect("error while running WoWS Stats Police desktop client");
}
