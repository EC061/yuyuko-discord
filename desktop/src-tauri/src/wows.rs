use chrono::{NaiveDateTime, Utc};
use notify::{Config, Event, EventKind, RecommendedWatcher, RecursiveMode, Watcher};
use serde::{Deserialize, Serialize};
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter};

const REPLAY_MAGIC: [u8; 4] = [0x12, 0x32, 0x34, 0x11];
const MAX_ARENA_JSON_BYTES: u64 = 2 * 1024 * 1024;

pub fn reject_unc_or_device_path(raw: &str) -> Result<(), String> {
    if raw.starts_with("\\\\") || raw.starts_with("//") {
        return Err("UNC and device paths are not permitted".to_string());
    }
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WowsPathStatus {
    pub path: Option<String>,
    pub valid: bool,
    pub replays_dir: Option<String>,
    pub replays_enabled: Option<bool>,
    pub detected_realm: Option<String>,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ArenaVehicle {
    pub name: String,
    pub ship_id: u64,
    pub relation: u8,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ParsedArenaInfo {
    pub map_name: String,
    pub map_display_name: String,
    pub match_group: String,
    pub game_logic: String,
    pub started_at: i64,
    pub player_name: String,
    pub vehicles: Vec<ArenaVehicle>,
    pub source_file: String,
}

#[derive(Debug, Deserialize)]
struct RawTempArena {
    #[serde(rename = "mapName", default)]
    map_name: String,
    #[serde(rename = "mapDisplayName", default)]
    map_display_name: String,
    #[serde(rename = "matchGroup", default)]
    match_group: String,
    #[serde(rename = "gameLogic", default)]
    game_logic: String,
    #[serde(rename = "dateTime", default)]
    date_time: String,
    #[serde(rename = "playerName", default)]
    player_name: String,
    #[serde(default)]
    vehicles: Vec<RawVehicle>,
}

#[derive(Debug, Deserialize)]
struct RawVehicle {
    #[serde(default)]
    name: String,
    #[serde(rename = "shipId", default)]
    ship_id: u64,
    #[serde(default)]
    relation: u8,
}

/// Detect whether `preferences.xml` explicitly disables replays (`<isReplayEnabled>false</isReplayEnabled>`).
pub fn check_replays_enabled(game_dir: &Path) -> Option<bool> {
    let pref_path = game_dir.join("preferences.xml");
    let content = fs::read_to_string(pref_path).ok()?;
    let lower = content.to_ascii_lowercase();
    if let Some(pos) = lower.find("<isreplayenabled>") {
        let rest = &lower[pos + "<isreplayenabled>".len()..];
        let val = rest.split("</isreplayenabled>").next()?.trim();
        return Some(val == "true" || val == "1");
    }
    // Modern WoWS enables replays by default unless explicitly set false
    Some(true)
}

/// Best-effort realm detection (`na` | `eu` | `asia`) from `game_info.xml` or `preferences.xml`.
pub fn detect_realm(game_dir: &Path) -> Option<String> {
    for fname in ["game_info.xml", "preferences.xml"] {
        if let Ok(content) = fs::read_to_string(game_dir.join(fname)) {
            let lower = content.to_ascii_lowercase();
            if lower.contains("wows.na") || lower.contains("worldofwarships.com") || lower.contains("wows_na") {
                return Some("na".to_string());
            }
            if lower.contains("wows.eu") || lower.contains("worldofwarships.eu") || lower.contains("wows_eu") {
                return Some("eu".to_string());
            }
            if lower.contains("wows.asia") || lower.contains("worldofwarships.asia") || lower.contains("wows_asia") {
                return Some("asia".to_string());
            }
        }
    }
    None
}

/// Validate a candidate World of Warships installation directory.
pub fn inspect_wows_dir(dir: &Path, source: &str) -> WowsPathStatus {
    let has_exe = dir.join("WorldOfWarships.exe").exists()
        || dir.join("bin").exists()
        || dir.join("replays").exists()
        || dir.join("preferences.xml").exists();
    if !dir.exists() || !has_exe {
        return WowsPathStatus {
            path: None,
            valid: false,
            replays_dir: None,
            replays_enabled: None,
            detected_realm: None,
            source: source.to_string(),
        };
    }

    let replays_dir = dir.join("replays");
    WowsPathStatus {
        path: Some(dir.to_string_lossy().to_string()),
        valid: true,
        replays_dir: Some(replays_dir.to_string_lossy().to_string()),
        replays_enabled: check_replays_enabled(dir),
        detected_realm: detect_realm(dir),
        source: source.to_string(),
    }
}

/// Auto-detect World of Warships install path across WGC, Steam, and common Windows drives.
pub fn auto_detect_wows_dir() -> WowsPathStatus {
    let mut candidates: Vec<(PathBuf, &str)> = Vec::new();

    // 1. Wargaming Game Center metadata (%ProgramData%\Wargaming.net\GameCenter\apps\wows*)
    if let Ok(program_data) = std::env::var("ProgramData") {
        let apps_dir = PathBuf::from(program_data)
            .join("Wargaming.net")
            .join("GameCenter")
            .join("apps");
        if let Ok(entries) = fs::read_dir(&apps_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
                if name.starts_with("wows") {
                    if let Ok(files) = fs::read_dir(entry.path()) {
                        for f in files.flatten() {
                            if let Ok(raw) = fs::read_to_string(f.path()) {
                                let trimmed = raw.trim();
                                if !trimmed.is_empty() {
                                    candidates.push((PathBuf::from(trimmed), "wgc"));
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // 2. Steam default & libraryfolders.vdf
    let steam_roots = [
        r"C:\Program Files (x86)\Steam",
        r"C:\Program Files\Steam",
        r"D:\Steam",
        r"D:\SteamLibrary",
        r"E:\SteamLibrary",
    ];
    for root in steam_roots {
        let p = PathBuf::from(root)
            .join("steamapps")
            .join("common")
            .join("World of Warships");
        candidates.push((p, "steam"));
        let vdf = PathBuf::from(root).join("steamapps").join("libraryfolders.vdf");
        if let Ok(text) = fs::read_to_string(vdf) {
            for line in text.lines() {
                if line.contains("\"path\"") {
                    let parts: Vec<&str> = line.split('"').collect();
                    if parts.len() >= 4 {
                        let lib = parts[3].replace("\\\\", "\\");
                        candidates.push((
                            PathBuf::from(lib)
                                .join("steamapps")
                                .join("common")
                                .join("World of Warships"),
                            "steam_vdf",
                        ));
                    }
                }
            }
        }
    }

    // 3. Common Wargaming standalone paths
    for drive in ["C", "D", "E", "F"] {
        for folder in [
            "Games\\World_of_Warships",
            "Games\\World_of_Warships_NA",
            "Games\\World_of_Warships_EU",
            "Games\\World_of_Warships_ASIA",
        ] {
            candidates.push((PathBuf::from(format!("{drive}:\\{folder}")), "common_path"));
        }
    }

    for (cand, src) in candidates {
        let status = inspect_wows_dir(&cand, src);
        if status.valid {
            return status;
        }
    }

    WowsPathStatus {
        path: None,
        valid: false,
        replays_dir: None,
        replays_enabled: None,
        detected_realm: None,
        source: "not_found".to_string(),
    }
}

/// Parse JSON bytes from `tempArenaInfo.json` into a normalized `ParsedArenaInfo`.
pub fn parse_arena_json_bytes(bytes: &[u8], source_file: &str) -> Result<ParsedArenaInfo, String> {
    let raw: RawTempArena =
        serde_json::from_slice(bytes).map_err(|e| format!("Invalid tempArenaInfo JSON: {e}"))?;
    if raw.vehicles.is_empty() {
        return Err("Arena JSON contains no vehicles".to_string());
    }
    let vehicles = raw
        .vehicles
        .into_iter()
        .filter(|v| !v.name.trim().is_empty())
        .map(|v| ArenaVehicle {
            name: v.name.trim().to_string(),
            ship_id: v.ship_id,
            relation: v.relation,
        })
        .collect::<Vec<_>>();
    let started_at = NaiveDateTime::parse_from_str(raw.date_time.trim(), "%d.%m.%Y %H:%M:%S")
        .map(|dt| dt.and_utc().timestamp())
        .unwrap_or_else(|_| Utc::now().timestamp());

    Ok(ParsedArenaInfo {
        map_name: raw.map_name,
        map_display_name: raw.map_display_name,
        match_group: if raw.match_group.is_empty() {
            "pvp".to_string()
        } else {
            raw.match_group
        },
        game_logic: raw.game_logic,
        started_at,
        player_name: raw.player_name,
        vehicles,
        source_file: source_file.to_string(),
    })
}

/// Read ONLY the 12-byte header + bounded metadata JSON block from a `.wowsreplay` file
/// without allocating the entire binary replay into RAM.
pub fn read_replay_header_file(path: &Path) -> Result<ParsedArenaInfo, String> {
    let raw_str = path.to_string_lossy();
    reject_unc_or_device_path(&raw_str)?;
    let ext_ok = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("wowsreplay"))
        .unwrap_or(false);
    if !ext_ok {
        return Err("Only .wowsreplay files are supported".to_string());
    }
    let mut file = File::open(path).map_err(|e| format!("Failed to open replay: {e}"))?;
    let mut header = [0u8; 12];
    file.read_exact(&mut header)
        .map_err(|_| "Replay file too short".to_string())?;
    if header[0..4] != REPLAY_MAGIC {
        return Err("Invalid .wowsreplay magic header".to_string());
    }
    let block_count = u32::from_le_bytes([header[4], header[5], header[6], header[7]]);
    if block_count == 0 {
        return Err("Replay contains zero metadata blocks".to_string());
    }
    let json_len = u32::from_le_bytes([header[8], header[9], header[10], header[11]]) as usize;
    if json_len == 0 || (json_len as u64) > MAX_ARENA_JSON_BYTES {
        return Err("Replay metadata block length out of bounds".to_string());
    }
    let mut json_buf = vec![0u8; json_len];
    file.read_exact(&mut json_buf)
        .map_err(|e| format!("Truncated replay metadata block: {e}"))?;
    parse_arena_json_bytes(&json_buf, &raw_str)
}

/// Parse the version-independent 12-byte header JSON block from any `.wowsreplay` bytes.
#[cfg(test)]
pub fn parse_replay_header_bytes(bytes: &[u8], source_file: &str) -> Result<ParsedArenaInfo, String> {
    if bytes.len() < 16 {
        return Err("Replay file too short".to_string());
    }
    if bytes[0..4] != REPLAY_MAGIC {
        return Err("Invalid .wowsreplay magic header".to_string());
    }
    let block_count = u32::from_le_bytes([bytes[4], bytes[5], bytes[6], bytes[7]]);
    if block_count == 0 {
        return Err("Replay contains zero metadata blocks".to_string());
    }
    let json_len = u32::from_le_bytes([bytes[8], bytes[9], bytes[10], bytes[11]]) as usize;
    if json_len == 0 || 12 + json_len > bytes.len() || (json_len as u64) > MAX_ARENA_JSON_BYTES {
        return Err("Replay metadata block length out of bounds".to_string());
    }
    parse_arena_json_bytes(&bytes[12..12 + json_len], source_file)
}

/// Read `tempArenaInfo.json` with bounded allocation (<= 2 MiB) and short retries.
pub fn read_arena_file_with_retry(path: &Path) -> Result<ParsedArenaInfo, String> {
    let source = path.to_string_lossy().to_string();
    let mut last_err = String::new();
    for delay_ms in [0u64, 150, 350, 700] {
        if delay_ms > 0 {
            std::thread::sleep(Duration::from_millis(delay_ms));
        }
        match File::open(path) {
            Ok(file) => {
                let mut buf = Vec::new();
                if let Err(e) = file.take(MAX_ARENA_JSON_BYTES + 1).read_to_end(&mut buf) {
                    last_err = format!("Failed to read {}: {e}", path.display());
                    continue;
                }
                if (buf.len() as u64) > MAX_ARENA_JSON_BYTES {
                    return Err("tempArenaInfo.json exceeds 2 MiB safety cap".to_string());
                }
                match parse_arena_json_bytes(&buf, &source) {
                    Ok(parsed) => return Ok(parsed),
                    Err(e) => last_err = e,
                }
            }
            Err(e) => last_err = format!("Failed to read {}: {e}", path.display()),
        }
    }
    Err(last_err)
}

/// Find any existing `tempArenaInfo.json` inside `<replays_dir>` or versioned subdirectories.
pub fn find_existing_arena_info(replays_dir: &Path) -> Option<PathBuf> {
    let direct = replays_dir.join("tempArenaInfo.json");
    if direct.exists() {
        return Some(direct);
    }
    let entries = fs::read_dir(replays_dir).ok()?;
    let mut best: Option<(std::time::SystemTime, PathBuf)> = None;
    for entry in entries.flatten() {
        if entry.path().is_dir() {
            let sub = entry.path().join("tempArenaInfo.json");
            if sub.exists() {
                if let Ok(meta) = fs::metadata(&sub) {
                    if let Ok(modified) = meta.modified() {
                        if best.as_ref().map(|(t, _)| modified > *t).unwrap_or(true) {
                            best = Some((modified, sub));
                        }
                    }
                }
            }
        }
    }
    best.map(|(_, p)| p)
}

pub struct ReplayWatcherState {
    watcher: Mutex<Option<RecommendedWatcher>>,
    watched_dir: Mutex<Option<PathBuf>>,
}

impl Default for ReplayWatcherState {
    fn default() -> Self {
        Self {
            watcher: Mutex::new(None),
            watched_dir: Mutex::new(None),
        }
    }
}

impl ReplayWatcherState {
    pub fn start_watching(&self, app: AppHandle, game_dir: PathBuf) -> Result<Option<ParsedArenaInfo>, String> {
        reject_unc_or_device_path(&game_dir.to_string_lossy())?;
        if !inspect_wows_dir(&game_dir, "watcher").valid {
            return Err("Selected folder is not a valid World of Warships installation directory".to_string());
        }
        let replays_dir = game_dir.join("replays");
        if !replays_dir.exists() {
            fs::create_dir_all(&replays_dir)
                .map_err(|e| format!("Cannot access replays dir {}: {e}", replays_dir.display()))?;
        }

        let app_clone = app.clone();
        let last_sig: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
        let last_sig_cb = Arc::clone(&last_sig);

        let mut watcher = RecommendedWatcher::new(
            move |res: notify::Result<Event>| {
                let Ok(event) = res else { return };
                match event.kind {
                    EventKind::Create(_) | EventKind::Modify(_) => {}
                    _ => return,
                }
                for path in event.paths {
                    let Some(fname) = path.file_name().and_then(|s| s.to_str()) else {
                        continue;
                    };
                    if fname.eq_ignore_ascii_case("tempArenaInfo.json") {
                        if let Ok(parsed) = read_arena_file_with_retry(&path) {
                            let mut roster = parsed
                                .vehicles
                                .iter()
                                .map(|v| format!("{}:{}", v.name.to_ascii_lowercase(), v.ship_id))
                                .collect::<Vec<_>>();
                            roster.sort();
                            let sig = format!(
                                "{}:{}:{}:{}",
                                parsed.map_name,
                                parsed.match_group,
                                parsed.started_at,
                                roster.join("|")
                            );
                            let mut guard = last_sig_cb.lock().unwrap();
                            if *guard != sig {
                                *guard = sig;
                                let _ = app_clone.emit("wows://arena-detected", &parsed);
                            }
                        }
                    } else if fname.to_ascii_lowercase().ends_with(".wowsreplay") {
                        let _ = app_clone.emit(
                            "wows://replay-created",
                            path.to_string_lossy().to_string(),
                        );
                    }
                }
            },
            Config::default(),
        )
        .map_err(|e| format!("Failed to create filesystem watcher: {e}"))?;

        watcher
            .watch(&replays_dir, RecursiveMode::Recursive)
            .map_err(|e| format!("Failed to watch {}: {e}", replays_dir.display()))?;

        *self.watcher.lock().unwrap() = Some(watcher);
        *self.watched_dir.lock().unwrap() = Some(replays_dir.clone());

        // Also check for an existing tempArenaInfo.json at startup (in case user launched mid-match)
        if let Some(existing) = find_existing_arena_info(&replays_dir) {
            if let Ok(parsed) = read_arena_file_with_retry(&existing) {
                return Ok(Some(parsed));
            }
        }
        Ok(None)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_temp_arena_json_and_replay_header() {
        let json = br#"{
            "mapName": "spaces/15_NE_north",
            "mapDisplayName": "North",
            "matchGroup": "pvp",
            "gameLogic": "Domination",
            "playerName": "Player_1159465670",
            "vehicles": [
                {"name": "Player_1159465670", "shipId": 4178523856, "relation": 0},
                {"name": "Ernesto_Amaro", "shipId": 4178524144, "relation": 2}
            ]
        }"#;
        let parsed = parse_arena_json_bytes(json, "tempArenaInfo.json").unwrap();
        assert_eq!(parsed.vehicles.len(), 2);
        assert_eq!(parsed.vehicles[0].ship_id, 4178523856);
        assert_eq!(parsed.vehicles[0].relation, 0);
        assert_eq!(parsed.vehicles[1].relation, 2);

        // Build synthetic .wowsreplay header: magic + block_count(1) + len + json + trailing binary
        let mut replay = Vec::new();
        replay.extend_from_slice(&REPLAY_MAGIC);
        replay.extend_from_slice(&1u32.to_le_bytes());
        replay.extend_from_slice(&(json.len() as u32).to_le_bytes());
        replay.extend_from_slice(json);
        replay.extend_from_slice(&[0xDE, 0xAD, 0xBE, 0xEF]);

        let from_replay = parse_replay_header_bytes(&replay, "test.wowsreplay").unwrap();
        assert_eq!(from_replay.map_name, "spaces/15_NE_north");
        assert_eq!(from_replay.vehicles.len(), 2);
    }

    #[test]
    fn checks_preferences_xml_replays_flag_and_realm() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(
            dir.path().join("preferences.xml"),
            "<root><isReplayEnabled>false</isReplayEnabled><host>https://worldofwarships.com</host></root>",
        )
        .unwrap();
        assert_eq!(check_replays_enabled(dir.path()), Some(false));
        assert_eq!(detect_realm(dir.path()).as_deref(), Some("na"));
    }
}
