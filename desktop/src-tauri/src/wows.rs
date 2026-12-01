use chrono::{Local, NaiveDateTime, TimeZone, Utc};
use notify::{Config, Event, EventKind, RecommendedWatcher, RecursiveMode, Watcher};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, UNIX_EPOCH};
use tauri::{AppHandle, Emitter};

const REPLAY_MAGIC: [u8; 4] = [0x12, 0x32, 0x34, 0x11];
const MAX_ARENA_JSON_BYTES: u64 = 2 * 1024 * 1024;
const MAX_CONFIG_TEXT_BYTES: u64 = 1024 * 1024;

/// True when `raw` is a Windows local verbatim drive path like `\\?\C:\...` (NOT `\\?\UNC\...`).
fn is_windows_verbatim_disk(raw: &str) -> bool {
    let b = raw.as_bytes();
    b.len() >= 7
        && &b[0..4] == br"\\?\"
        && b[4].is_ascii_alphabetic()
        && b[5] == b':'
        && (b[6] == b'\\' || b[6] == b'/')
}

/// Strip the `\\?\` prefix from Windows local verbatim drive paths (`\\?\C:\foo` -> `C:\foo`).
fn strip_windows_verbatim_disk(path: PathBuf) -> PathBuf {
    let s = path.to_string_lossy();
    if is_windows_verbatim_disk(&s) {
        PathBuf::from(&s[4..])
    } else {
        path
    }
}

pub fn reject_unc_or_device_path(raw: &str) -> Result<(), String> {
    let trimmed = raw.trim();
    if is_windows_verbatim_disk(trimmed) {
        return Ok(());
    }
    let bytes = trimmed.as_bytes();
    // Block UNC, verbatim UNC, device namespace, and mixed-slash Windows UNC prefixes (\\, //, \/, /\)
    if bytes.len() >= 2
        && (bytes[0] == b'\\' || bytes[0] == b'/')
        && (bytes[1] == b'\\' || bytes[1] == b'/')
    {
        return Err("UNC and device paths are not permitted".to_string());
    }
    let upper = trimmed.to_ascii_uppercase();
    if upper.starts_with(r"\\?\UNC\") || upper.starts_with(r"\\.\") {
        return Err("UNC and device paths are not permitted".to_string());
    }
    for comp in Path::new(trimmed).components() {
        if let std::path::Component::Prefix(pref) = comp {
            match pref.kind() {
                std::path::Prefix::UNC(_, _)
                | std::path::Prefix::VerbatimUNC(_, _)
                | std::path::Prefix::DeviceNS(_) => {
                    return Err("UNC and device paths are not permitted".to_string());
                }
                _ => {}
            }
        }
    }
    Ok(())
}

fn verify_canonical_local_path(path: &Path) -> Result<PathBuf, String> {
    reject_unc_or_device_path(&path.to_string_lossy())?;
    let canon = fs::canonicalize(path).map_err(|e| format!("Cannot resolve path: {e}"))?;
    let canon_str = canon.to_string_lossy();
    let upper = canon_str.to_ascii_uppercase();
    if upper.starts_with(r"\\?\UNC\") || upper.starts_with(r"\\.\") {
        return Err("Resolved path points to a UNC or device location".to_string());
    }
    for comp in canon.components() {
        if let std::path::Component::Prefix(pref) = comp {
            match pref.kind() {
                std::path::Prefix::UNC(_, _)
                | std::path::Prefix::VerbatimUNC(_, _)
                | std::path::Prefix::DeviceNS(_) => {
                    return Err("Resolved path points to a UNC or device location".to_string());
                }
                _ => {}
            }
        }
    }
    Ok(strip_windows_verbatim_disk(canon))
}

fn read_bounded_text(path: &Path) -> Option<String> {
    let canon = verify_canonical_local_path(path).ok()?;
    let file = File::open(canon).ok()?;
    let mut buf = String::new();
    file.take(MAX_CONFIG_TEXT_BYTES).read_to_string(&mut buf).ok()?;
    Some(buf)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WowsPathStatus {
    pub path: Option<String>,
    pub valid: bool,
    pub replays_dir: Option<String>,
    pub replays_enabled: Option<bool>,
    pub detected_realm: Option<String>,
    pub source: String,
    pub error: Option<String>,
    pub missing_items: Vec<String>,
    pub suggested_path: Option<String>,
    pub has_replays_dir: bool,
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
    let content = read_bounded_text(&pref_path)?;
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
        if let Some(content) = read_bounded_text(&game_dir.join(fname)) {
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

fn has_numeric_bin_subdir(dir: &Path) -> bool {
    let bin = dir.join("bin");
    if !bin.is_dir() {
        return false;
    }
    let Ok(entries) = fs::read_dir(&bin) else {
        return false;
    };
    entries.flatten().any(|e| {
        e.path().is_dir()
            && e.file_name()
                .to_str()
                .map(|name| !name.is_empty() && name.chars().all(|c| c.is_ascii_digit()))
                .unwrap_or(false)
    })
}

fn has_wows_root_markers(dir: &Path) -> bool {
    if !dir.is_dir() {
        return false;
    }
    let has_exe = dir.join("WorldOfWarships.exe").is_file();
    let has_game_info = dir.join("game_info.xml").is_file();
    let has_versioned_bin = has_numeric_bin_subdir(dir);
    has_exe || has_game_info || has_versioned_bin
}

/// Validate a candidate World of Warships installation directory.
pub fn inspect_wows_dir(dir: &Path, source: &str) -> WowsPathStatus {
    let raw_str = dir.to_string_lossy().to_string();
    if reject_unc_or_device_path(&raw_str).is_err() {
        return WowsPathStatus {
            path: Some(raw_str),
            valid: false,
            replays_dir: None,
            replays_enabled: None,
            detected_realm: None,
            source: source.to_string(),
            error: Some("unc_not_allowed".to_string()),
            missing_items: vec![],
            suggested_path: None,
            has_replays_dir: false,
        };
    }

    if !dir.exists() || !dir.is_dir() {
        return WowsPathStatus {
            path: Some(raw_str),
            valid: false,
            replays_dir: None,
            replays_enabled: None,
            detected_realm: None,
            source: source.to_string(),
            error: Some("not_a_directory".to_string()),
            missing_items: vec!["WorldOfWarships.exe / bin/<build> / game_info.xml".to_string()],
            suggested_path: None,
            has_replays_dir: false,
        };
    }

    if verify_canonical_local_path(dir).is_err() {
        return WowsPathStatus {
            path: Some(raw_str),
            valid: false,
            replays_dir: None,
            replays_enabled: None,
            detected_realm: None,
            source: source.to_string(),
            error: Some("unc_not_allowed".to_string()),
            missing_items: vec![],
            suggested_path: None,
            has_replays_dir: false,
        };
    }

    if !has_wows_root_markers(dir) {
        // Walk up to 2 parents in case user picked replays/, replays/<ver>/, or bin/<build>/
        let mut suggested: Option<String> = None;
        let mut cur = dir.parent();
        for _ in 0..2 {
            if let Some(p) = cur {
                if has_wows_root_markers(p) {
                    suggested = Some(p.to_string_lossy().to_string());
                    break;
                }
                cur = p.parent();
            }
        }
        let err_code = if suggested.is_some() {
            "selected_subfolder"
        } else {
            "missing_wows_structure"
        };
        let mut missing = Vec::new();
        if !dir.join("WorldOfWarships.exe").is_file() {
            missing.push("WorldOfWarships.exe".to_string());
        }
        if !has_numeric_bin_subdir(dir) {
            missing.push("bin/<build>/".to_string());
        }
        if !dir.join("game_info.xml").is_file() {
            missing.push("game_info.xml".to_string());
        }
        if !dir.join("replays").is_dir() {
            missing.push("replays/".to_string());
        }
        return WowsPathStatus {
            path: Some(raw_str),
            valid: false,
            replays_dir: None,
            replays_enabled: None,
            detected_realm: None,
            source: source.to_string(),
            error: Some(err_code.to_string()),
            missing_items: missing,
            suggested_path: suggested,
            has_replays_dir: false,
        };
    }

    let replays_dir = dir.join("replays");
    if replays_dir.exists() && !replays_dir.is_dir() {
        return WowsPathStatus {
            path: Some(raw_str),
            valid: false,
            replays_dir: None,
            replays_enabled: check_replays_enabled(dir),
            detected_realm: detect_realm(dir),
            source: source.to_string(),
            error: Some("replays_path_is_file".to_string()),
            missing_items: vec!["replays/ (directory)".to_string()],
            suggested_path: None,
            has_replays_dir: false,
        };
    }

    let has_replays_dir = replays_dir.is_dir();
    let missing_items = if has_replays_dir {
        vec![]
    } else {
        vec!["replays/".to_string()]
    };
    WowsPathStatus {
        path: Some(raw_str),
        valid: true,
        replays_dir: Some(replays_dir.to_string_lossy().to_string()),
        replays_enabled: check_replays_enabled(dir),
        detected_realm: detect_realm(dir),
        source: source.to_string(),
        error: None,
        missing_items,
        suggested_path: None,
        has_replays_dir,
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
                            if let Some(raw) = read_bounded_text(&f.path()) {
                                let trimmed = raw.trim();
                                if !trimmed.is_empty() && reject_unc_or_device_path(trimmed).is_ok() {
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
        if let Some(text) = read_bounded_text(&vdf) {
            for line in text.lines() {
                if line.contains("\"path\"") {
                    let parts: Vec<&str> = line.split('"').collect();
                    if parts.len() >= 4 {
                        let lib = parts[3].replace("\\\\", "\\");
                        if reject_unc_or_device_path(&lib).is_ok() {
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
    }

    // 3. Common Wargaming standalone paths
    for drive in ["C", "D", "E", "F"] {
        for folder in [
            "World_of_Warships",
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
        error: Some("not_found".to_string()),
        missing_items: vec![],
        suggested_path: None,
        has_replays_dir: false,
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
    // WoWS writes `dateTime` in the player's local OS timezone (DD.MM.YYYY HH:MM:SS), NOT UTC.
    let started_at = NaiveDateTime::parse_from_str(raw.date_time.trim(), "%d.%m.%Y %H:%M:%S")
        .ok()
        .and_then(|dt| Local.from_local_datetime(&dt).earliest())
        .map(|dt| dt.timestamp())
        .unwrap_or_else(|| Utc::now().timestamp());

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

/// Returns true only when a `.wowsreplay` file's 12-byte header has `block_count >= 2`,
/// indicating WoWS has flushed the end-of-battle results metadata block (not mid-match streaming writes).
pub fn replay_has_postbattle_block(path: &Path) -> bool {
    let Ok(mut file) = File::open(path) else {
        return false;
    };
    let mut header = [0u8; 12];
    if file.read_exact(&mut header).is_err() {
        return false;
    }
    if header[0..4] != REPLAY_MAGIC {
        return false;
    }
    let block_count = u32::from_le_bytes([header[4], header[5], header[6], header[7]]);
    block_count >= 2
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
    let canonical = verify_canonical_local_path(path)?;
    let mut file = File::open(&canonical).map_err(|e| format!("Failed to open replay: {e}"))?;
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

/// Validate a user/watcher-supplied replay path (local, `.wowsreplay`, canonicalized).
pub fn validate_replay_path(raw: &str) -> Result<PathBuf, String> {
    reject_unc_or_device_path(raw)?;
    let path = PathBuf::from(raw);
    let ext_ok = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("wowsreplay"))
        .unwrap_or(false);
    if !ext_ok {
        return Err("Only .wowsreplay files are supported".to_string());
    }
    verify_canonical_local_path(&path)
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

/// Find any existing `tempArenaInfo.json` inside `<replays_dir>` or nested subdirectories (up to depth 2).
pub fn find_existing_arena_info(replays_dir: &Path) -> Option<PathBuf> {
    let direct = replays_dir.join("tempArenaInfo.json");
    if direct.exists() {
        return Some(direct);
    }
    let mut best: Option<(std::time::SystemTime, PathBuf)> = None;
    let mut stack: Vec<(PathBuf, u8)> = vec![(replays_dir.to_path_buf(), 2)];
    while let Some((dir, depth_left)) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_symlink() || !ft.is_dir() {
                continue;
            }
            let p = entry.path();
            let sub = p.join("tempArenaInfo.json");
            if sub.exists() {
                if let Ok(meta) = fs::metadata(&sub) {
                    if let Ok(modified) = meta.modified() {
                        if best.as_ref().map(|(t, _)| modified > *t).unwrap_or(true) {
                            best = Some((modified, sub));
                        }
                    }
                }
            }
            if depth_left > 1 {
                stack.push((p, depth_left - 1));
            }
        }
    }
    best.map(|(_, p)| p)
}

#[derive(Default)]
struct WatcherInner {
    watcher: Option<RecommendedWatcher>,
    watched_dir: Option<PathBuf>,
    generation: u64,
}

#[derive(Clone, Default)]
pub struct ReplayWatcherState {
    inner: Arc<Mutex<WatcherInner>>,
}

impl ReplayWatcherState {
    pub fn stop_watching(&self) {
        let mut guard = self.inner.lock().unwrap();
        guard.generation = guard.generation.wrapping_add(1);
        guard.watcher = None;
        guard.watched_dir = None;
    }

    pub fn start_watching(&self, app: AppHandle, game_dir: PathBuf) -> Result<Option<ParsedArenaInfo>, String> {
        let my_gen = {
            let mut guard = self.inner.lock().unwrap();
            guard.generation = guard.generation.wrapping_add(1);
            // Drop any previous watcher immediately while we prepare the new one
            guard.watcher = None;
            guard.watched_dir = None;
            guard.generation
        };

        reject_unc_or_device_path(&game_dir.to_string_lossy())?;
        let inspected = inspect_wows_dir(&game_dir, "watcher");
        if !inspected.valid {
            return Err("Selected folder is not a valid World of Warships installation directory".to_string());
        }
        let replays_dir = game_dir.join("replays");
        if !replays_dir.exists() {
            fs::create_dir_all(&replays_dir).map_err(|e| {
                format!(
                    "Replays folder does not exist yet and could not be created ({}): {e}. Start one battle or check folder permissions.",
                    replays_dir.display()
                )
            })?;
        }
        verify_canonical_local_path(&replays_dir)?;
        let watch_target = replays_dir.clone();
        let watch_mode = RecursiveMode::Recursive;

        let app_clone = app.clone();
        let active_sig: Arc<Mutex<Option<String>>> = Arc::new(Mutex::new(None));
        let active_sig_cb = Arc::clone(&active_sig);
        // Key by path -> ((size, mtime_ns), last_emitted_at) so subsequent flushes re-emit cleanly
        // while coalescing rapid bursts within 2 seconds.
        let notified_replays: Arc<Mutex<HashMap<PathBuf, ((u64, u128), Instant)>>> =
            Arc::new(Mutex::new(HashMap::new()));
        let notified_replays_cb = Arc::clone(&notified_replays);

        let mut watcher = RecommendedWatcher::new(
            move |res: notify::Result<Event>| {
                let Ok(event) = res else { return };
                let is_remove = matches!(event.kind, EventKind::Remove(_));
                let is_write = matches!(event.kind, EventKind::Create(_) | EventKind::Modify(_));
                if !is_remove && !is_write {
                    return;
                }
                for path in event.paths {
                    let Some(fname) = path.file_name().and_then(|s| s.to_str()) else {
                        continue;
                    };
                    if fname.eq_ignore_ascii_case("tempArenaInfo.json") {
                        if is_remove {
                            // WoWS deletes tempArenaInfo.json when leaving the battle / returning to port.
                            let had_active = active_sig_cb.lock().unwrap().take().is_some();
                            if had_active {
                                let _ = app_clone.emit("wows://battle-ended", "temp_arena_removed");
                            }
                            continue;
                        }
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
                            let mut guard = active_sig_cb.lock().unwrap();
                            if guard.as_deref() != Some(sig.as_str()) {
                                *guard = Some(sig);
                                let _ = app_clone.emit("wows://arena-detected", &parsed);
                            }
                        }
                    } else if is_write && fname.to_ascii_lowercase().ends_with(".wowsreplay") {
                        // Skip disappeared old paths from rename events (e.g., temp.wowsreplay -> named file).
                        if !path.exists() {
                            continue;
                        }
                        // WoWS streams packets continuously during a match (block_count == 1).
                        // Re-emit whenever a post-battle replay file's (size, mtime) advances.
                        if replay_has_postbattle_block(&path) {
                            let Ok(meta) = fs::metadata(&path) else {
                                continue;
                            };
                            let mtime_ns = meta
                                .modified()
                                .ok()
                                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                                .map(|d| d.as_nanos())
                                .unwrap_or(0);
                            let fp = (meta.len(), mtime_ns);
                            let now_inst = Instant::now();
                            let mut seen = notified_replays_cb.lock().unwrap();
                            if seen.len() > 256 {
                                seen.clear();
                            }
                            let should_emit = match seen.get(&path) {
                                None => true,
                                Some((prev_fp, prev_at)) => {
                                    *prev_fp != fp && now_inst.duration_since(*prev_at) >= Duration::from_secs(2)
                                }
                            };
                            if should_emit {
                                seen.insert(path.clone(), (fp, now_inst));
                                let _ = app_clone.emit(
                                    "wows://replay-created",
                                    path.to_string_lossy().to_string(),
                                );
                            }
                        }
                    }
                }
            },
            Config::default(),
        )
        .map_err(|e| format!("Failed to create filesystem watcher: {e}"))?;

        watcher
            .watch(&watch_target, watch_mode)
            .map_err(|e| format!("Failed to watch {}: {e}", watch_target.display()))?;

        {
            let mut guard = self.inner.lock().unwrap();
            if guard.generation != my_gen {
                // Another start_watching or stop_watching superseded us; drop this watcher cleanly
                return Err("superseded".to_string());
            }
            guard.watcher = Some(watcher);
            guard.watched_dir = Some(watch_target);
        }

        // Also check for an existing tempArenaInfo.json at startup (in case user launched mid-match)
        let existing_arena = find_existing_arena_info(&replays_dir)
            .and_then(|existing| read_arena_file_with_retry(&existing).ok());
        if self.inner.lock().unwrap().generation != my_gen {
            return Err("superseded".to_string());
        }
        Ok(existing_arena)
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

    #[test]
    fn validates_wows_directory_structure_strictly() {
        // 1. Random empty directory or generic bin/ without numeric build fails
        let junk = tempfile::tempdir().unwrap();
        fs::create_dir_all(junk.path().join("bin").join("not_numeric")).unwrap();
        let bad = inspect_wows_dir(junk.path(), "manual");
        assert!(!bad.valid);
        assert_eq!(bad.error.as_deref(), Some("missing_wows_structure"));
        assert_eq!(bad.path.as_deref(), Some(junk.path().to_string_lossy().as_ref()));
        assert!(!bad.missing_items.is_empty());

        // 2. Valid WoWS root with numeric bin/<build> (Steam/WGC layout) without replays/ yet
        let root = tempfile::tempdir().unwrap();
        fs::create_dir_all(root.path().join("bin").join("8543210")).unwrap();
        let ok_no_replays = inspect_wows_dir(root.path(), "manual");
        assert!(ok_no_replays.valid);
        assert!(!ok_no_replays.has_replays_dir);
        assert!(find_existing_arena_info(&root.path().join("replays")).is_none());

        // 3. Picking replays/ or replays/13.10.0/ detects subfolder and suggests parent root
        let nested = root.path().join("replays").join("13.10.0");
        fs::create_dir_all(&nested).unwrap();
        let sub = inspect_wows_dir(&nested, "manual");
        assert!(!sub.valid);
        assert_eq!(sub.error.as_deref(), Some("selected_subfolder"));
        assert_eq!(sub.suggested_path.as_deref(), Some(root.path().to_string_lossy().as_ref()));

        // 4. UNC and mixed-slash UNC paths return structured error
        for raw in [r"\\server\share\wows", "//server/share/wows", r"\/server/share/wows", r"/\server\share\wows"] {
            let unc = inspect_wows_dir(Path::new(raw), "manual");
            assert!(!unc.valid, "expected invalid for {raw}");
            assert_eq!(unc.error.as_deref(), Some("unc_not_allowed"));
        }
    }

    #[test]
    fn detects_postbattle_replay_block_count() {
        let dir = tempfile::tempdir().unwrap();
        let in_progress = dir.path().join("live.wowsreplay");
        let mut raw_live = Vec::new();
        raw_live.extend_from_slice(&REPLAY_MAGIC);
        raw_live.extend_from_slice(&1u32.to_le_bytes()); // block_count=1 while match is still running
        raw_live.extend_from_slice(&2u32.to_le_bytes());
        raw_live.extend_from_slice(b"{}");
        fs::write(&in_progress, raw_live).unwrap();
        assert!(!replay_has_postbattle_block(&in_progress));

        let finished = dir.path().join("done.wowsreplay");
        let mut raw_done = Vec::new();
        raw_done.extend_from_slice(&REPLAY_MAGIC);
        raw_done.extend_from_slice(&2u32.to_le_bytes()); // block_count=2 once post-battle summary block is written
        raw_done.extend_from_slice(&2u32.to_le_bytes());
        raw_done.extend_from_slice(b"{}");
        fs::write(&finished, raw_done).unwrap();
        assert!(replay_has_postbattle_block(&finished));
    }
}
