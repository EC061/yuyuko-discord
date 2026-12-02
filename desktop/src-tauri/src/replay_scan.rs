//! Local `.wowsreplay` discovery, roster/header matching, write-stability guard,
//! and lossless battle-results extraction for post-summary replay attachment.
//!
//! Supports all WoWS replay folder layouts:
//! - Flat `<game_dir>/replays/*.wowsreplay` (no version folder)
//! - Versioned `<game_dir>/replays/<version>/*.wowsreplay`
//! - Nested `<game_dir>/replays/<region>/<version>/*.wowsreplay` (up to depth 2)
//! - Optional `<game_dir>/bin/<build>/replays/` (flat + depth 1)

use crate::replay_results::{self, ExtractError};
use crate::wows::{
    check_replays_enabled, find_existing_arena_info, inspect_wows_dir, read_arena_file_with_retry,
    read_replay_header_file, reject_unc_or_device_path, validate_replay_path, ParsedArenaInfo,
};
use chrono::{Local, NaiveDateTime, TimeZone};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const MAX_SCAN_ENTRIES: usize = 100_000;
const MAX_HEADER_INSPECTS: usize = 16;
const NARROW_WINDOW_SECS: i64 = 20 * 60;
const WIDE_WINDOW_SECS: i64 = 6 * 3600;
const MTIME_EARLY_MARGIN_SECS: i64 = 5 * 60;
const MTIME_LATE_MARGIN_SECS: i64 = 75 * 60;
const RECENT_MTIME_GUARD_SECS: u64 = 15;
const STABILITY_RECHECK_MS: u64 = 400;
const MAX_CACHE_ENTRIES: usize = 512;

#[derive(Debug, Clone, Deserialize)]
pub struct RosterEntry {
    pub name: String,
    pub ship_id: u64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ReplayMatchQuery {
    #[allow(dead_code)]
    pub match_id: String,
    pub map_name: String,
    pub match_group: String,
    pub started_at: i64,
    pub self_name: String,
    pub roster: Vec<RosterEntry>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ScanReason {
    WowsPathMissing,
    ReplaysDirMissing,
    ReplaysDisabled,
    UnsupportedPath,
    ReplayNotFound,
    ReplayStillWriting,
    ReplayLocked,
    ReplayIncompleteNoResults,
    ReplayParseError,
    RosterMismatch,
    SelfMismatch,
    MapMismatch,
    ModeMismatch,
    TimeMismatch,
    AmbiguousCandidates,
}

#[derive(Debug, Clone, Serialize)]
pub struct ReplayHeaderMeta {
    pub map_name: String,
    pub match_group: String,
    pub started_at: i64,
}

#[derive(Debug, Clone, Serialize)]
pub struct CandidateInfo {
    pub path: String,
    pub started_at: i64,
    pub mtime: i64,
    pub size: u64,
    pub map_name: String,
    pub player_name: String,
    pub roster_overlap: f32,
    pub failed_checks: Vec<ScanReason>,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScanDiagnostics {
    pub replays_dir: Option<String>,
    pub dirs_scanned: u32,
    pub files_seen: u32,
    pub files_in_window: u32,
    pub near_misses: Vec<CandidateInfo>,
    pub elapsed_ms: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum ReplayScanOutcome {
    Found {
        replay_path: String,
        file_name: String,
        fingerprint: String,
        client_version: String,
        arena_unique_id: Option<String>,
        replay_header: ReplayHeaderMeta,
        results_json: String,
        diagnostics: ScanDiagnostics,
    },
    Pending {
        reason: ScanReason,
        replay_path: Option<String>,
        file_name: Option<String>,
        retry_after_ms: u64,
        diagnostics: ScanDiagnostics,
    },
    Failed {
        reason: ScanReason,
        terminal: bool,
        replay_path: Option<String>,
        file_name: Option<String>,
        diagnostics: ScanDiagnostics,
    },
}

#[derive(Debug, Clone)]
struct CachedHeader {
    size: u64,
    mtime_ns: u128,
    info: ParsedArenaInfo,
}

static HEADER_CACHE: LazyLock<Mutex<HashMap<PathBuf, CachedHeader>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));
static STABLE_NO_RESULTS_CACHE: LazyLock<Mutex<HashSet<(PathBuf, u64, u128)>>> =
    LazyLock::new(|| Mutex::new(HashSet::new()));

#[derive(Debug, Clone, Copy)]
struct ScanOpts {
    recent_mtime_guard_secs: u64,
    stability_recheck_ms: u64,
}

impl Default for ScanOpts {
    fn default() -> Self {
        Self {
            recent_mtime_guard_secs: RECENT_MTIME_GUARD_SECS,
            stability_recheck_ms: STABILITY_RECHECK_MS,
        }
    }
}

#[derive(Debug, Clone)]
struct DiscoveredFile {
    path: PathBuf,
    file_name: String,
    size: u64,
    mtime_secs: i64,
    mtime_ns: u128,
    is_temp: bool,
}

fn system_time_parts(st: SystemTime) -> (i64, u128) {
    match st.duration_since(UNIX_EPOCH) {
        Ok(d) => (d.as_secs() as i64, d.as_nanos()),
        Err(_) => (0, 0),
    }
}

fn normalized_roster_from_entries(entries: &[RosterEntry]) -> Vec<(String, u64)> {
    let mut out = entries
        .iter()
        .map(|e| (e.name.trim().to_ascii_lowercase(), e.ship_id))
        .collect::<Vec<_>>();
    out.sort();
    out
}

fn normalized_roster_from_arena(info: &ParsedArenaInfo) -> Vec<(String, u64)> {
    let mut out = info
        .vehicles
        .iter()
        .map(|v| (v.name.trim().to_ascii_lowercase(), v.ship_id))
        .collect::<Vec<_>>();
    out.sort();
    out
}

fn roster_overlap_ratio(a: &[(String, u64)], b: &[(String, u64)]) -> f32 {
    if a.is_empty() && b.is_empty() {
        return 1.0;
    }
    let set_a: HashSet<&(String, u64)> = a.iter().collect();
    let set_b: HashSet<&(String, u64)> = b.iter().collect();
    let inter = set_a.intersection(&set_b).count() as f32;
    let uni = set_a.union(&set_b).count() as f32;
    if uni <= 0.0 {
        0.0
    } else {
        inter / uni
    }
}

/// Parse leading `YYYYMMDD_HHMMSS_` from a `.wowsreplay` filename into local Unix timestamp.
fn parse_filename_timestamp(file_name: &str) -> Option<i64> {
    let bytes = file_name.as_bytes();
    if bytes.len() < 16 || bytes[8] != b'_' || bytes[15] != b'_' {
        return None;
    }
    let date_part = std::str::from_utf8(&bytes[0..8]).ok()?;
    let time_part = std::str::from_utf8(&bytes[9..15]).ok()?;
    if !date_part.chars().all(|c| c.is_ascii_digit())
        || !time_part.chars().all(|c| c.is_ascii_digit())
    {
        return None;
    }
    let combined = format!("{date_part}_{time_part}");
    let ndt = NaiveDateTime::parse_from_str(&combined, "%Y%m%d_%H%M%S").ok()?;
    Local
        .from_local_datetime(&ndt)
        .earliest()
        .map(|dt| dt.timestamp())
}

fn read_header_cached(path: &Path, size: u64, mtime_ns: u128) -> Result<ParsedArenaInfo, String> {
    {
        let cache = HEADER_CACHE.lock().unwrap();
        if let Some(hit) = cache.get(path) {
            if hit.size == size && hit.mtime_ns == mtime_ns {
                return Ok(hit.info.clone());
            }
        }
    }
    let parsed = read_replay_header_file(path)?;
    {
        let mut cache = HEADER_CACHE.lock().unwrap();
        if cache.len() >= MAX_CACHE_ENTRIES {
            cache.clear();
        }
        cache.insert(
            path.to_path_buf(),
            CachedHeader {
                size,
                mtime_ns,
                info: parsed.clone(),
            },
        );
    }
    Ok(parsed)
}

/// Collect all candidate replay root directories under a validated WoWS installation:
/// - `<game_dir>/replays` (scanned flat + nested up to depth 2)
/// - `<game_dir>/bin/<numeric_build>/replays` (if any build keeps replays there)
///
/// Uses raw paths under `game_dir` (already validated by `inspect_wows_dir`) to avoid Windows
/// `\\?\` verbatim prefixes and unnecessary per-file handle opens.
fn collect_replay_roots(game_dir: &Path) -> Vec<(PathBuf, u8)> {
    let mut roots: Vec<(PathBuf, u8)> = Vec::new();
    let mut seen: HashSet<PathBuf> = HashSet::new();

    let primary = game_dir.join("replays");
    if primary.is_dir() && seen.insert(primary.clone()) {
        roots.push((primary, 2));
    }

    let bin_dir = game_dir.join("bin");
    if let Ok(entries) = fs::read_dir(&bin_dir) {
        for entry in entries.flatten() {
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_symlink() || !ft.is_dir() {
                continue;
            }
            let name = entry.file_name();
            let is_numeric = name
                .to_str()
                .map(|s| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit()))
                .unwrap_or(false);
            if !is_numeric {
                continue;
            }
            let sub_replays = entry.path().join("replays");
            if sub_replays.is_dir() && seen.insert(sub_replays.clone()) {
                roots.push((sub_replays, 1));
            }
        }
    }
    roots
}

fn enumerate_replays_in_roots(roots: &[(PathBuf, u8)]) -> (Vec<DiscoveredFile>, u32, u32) {
    let mut files: Vec<DiscoveredFile> = Vec::new();
    let mut seen_paths: HashSet<PathBuf> = HashSet::new();
    let mut dirs_scanned: u32 = 0;
    let mut entries_visited: usize = 0;

    let mut stack: Vec<(PathBuf, u8)> = roots.to_vec();
    'walk: while let Some((dir, depth_left)) = stack.pop() {
        dirs_scanned += 1;
        let Ok(rd) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in rd.flatten() {
            entries_visited += 1;
            if entries_visited > MAX_SCAN_ENTRIES {
                break 'walk;
            }
            let Ok(ft) = entry.file_type() else { continue };
            if ft.is_symlink() {
                continue;
            }
            let path = entry.path();
            if ft.is_dir() {
                if depth_left > 0 {
                    stack.push((path, depth_left - 1));
                }
                continue;
            }
            if !ft.is_file() {
                continue;
            }
            let ext_ok = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("wowsreplay"))
                .unwrap_or(false);
            if !ext_ok {
                continue;
            }
            if !seen_paths.insert(path.clone()) {
                continue;
            }
            let file_name = entry.file_name().to_string_lossy().to_string();
            let Ok(meta) = entry.metadata() else { continue };
            let (mtime_secs, mtime_ns) = meta
                .modified()
                .map(system_time_parts)
                .unwrap_or((0, 0));
            let is_temp = file_name.eq_ignore_ascii_case("temp.wowsreplay");
            files.push(DiscoveredFile {
                path,
                file_name,
                size: meta.len(),
                mtime_secs,
                mtime_ns,
                is_temp,
            });
        }
    }
    let files_seen = files.len() as u32;
    (files, dirs_scanned, files_seen)
}

fn is_in_narrow_window(f: &DiscoveredFile, started_at: i64) -> bool {
    if f.is_temp {
        return true;
    }
    if let Some(ts) = parse_filename_timestamp(&f.file_name) {
        return (ts - started_at).abs() <= NARROW_WINDOW_SECS;
    }
    f.mtime_secs >= started_at - MTIME_EARLY_MARGIN_SECS
        && f.mtime_secs <= started_at + MTIME_LATE_MARGIN_SECS
}

fn is_in_wide_window(f: &DiscoveredFile, started_at: i64) -> bool {
    if f.is_temp {
        return true;
    }
    (f.mtime_secs - started_at).abs() <= WIDE_WINDOW_SECS
}

/// Mirror backend `normalize_match_bucket` aliases so scanner & server agree on mode compatibility.
fn normalize_mode_key(raw: &str) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "pvp" | "random" | "pvp_solo" | "pvp_div2" | "pvp_div3" => "pvp".to_string(),
        "ranked" | "rank" | "rank_solo" | "ranked_solo" => "rank_solo".to_string(),
        "cooperative" | "coop" | "pve" => "pve".to_string(),
        other => other.to_string(),
    }
}

fn evaluate_header(
    header: &ParsedArenaInfo,
    query: &ReplayMatchQuery,
    query_roster: &[(String, u64)],
    max_time_diff_secs: i64,
) -> (Vec<ScanReason>, f32) {
    let mut failed = Vec::new();
    let cand_roster = normalized_roster_from_arena(header);
    let overlap = roster_overlap_ratio(query_roster, &cand_roster);

    if !query.self_name.trim().is_empty()
        && !header
            .player_name
            .trim()
            .eq_ignore_ascii_case(query.self_name.trim())
    {
        failed.push(ScanReason::SelfMismatch);
    }
    if !query.map_name.trim().is_empty()
        && !header.map_name.trim().is_empty()
        && !header
            .map_name
            .trim()
            .eq_ignore_ascii_case(query.map_name.trim())
    {
        failed.push(ScanReason::MapMismatch);
    }
    if !query.match_group.trim().is_empty()
        && !header.match_group.trim().is_empty()
        && normalize_mode_key(&query.match_group) != normalize_mode_key(&header.match_group)
    {
        failed.push(ScanReason::ModeMismatch);
    }
    if cand_roster != query_roster {
        failed.push(ScanReason::RosterMismatch);
    }
    if max_time_diff_secs > 0
        && query.started_at > 0
        && header.started_at > 0
        && (header.started_at - query.started_at).abs() > max_time_diff_secs
    {
        failed.push(ScanReason::TimeMismatch);
    }

    (failed, overlap)
}

fn extract_arena_unique_id_str(results: &serde_json::Value) -> Option<String> {
    let raw = results.get("arenaUniqueID")?;
    if let Some(u) = raw.as_u64() {
        return (u > 0).then(|| u.to_string());
    }
    if let Some(i) = raw.as_i64() {
        return (i > 0).then(|| i.to_string());
    }
    if let Some(s) = raw.as_str() {
        let trimmed = s.trim();
        if !trimmed.is_empty() && trimmed.chars().all(|c| c.is_ascii_digit()) {
            return Some(trimmed.to_string());
        }
    }
    None
}

fn is_active_battle_matching_roster(roots: &[(PathBuf, u8)], query_roster: &[(String, u64)]) -> bool {
    for (root, _) in roots {
        if let Some(arena_path) = find_existing_arena_info(root) {
            if let Ok(parsed) = read_arena_file_with_retry(&arena_path) {
                if normalized_roster_from_arena(&parsed) == query_roster {
                    return true;
                }
            }
        }
    }
    false
}

fn check_still_writing(
    file: &DiscoveredFile,
    roots: &[(PathBuf, u8)],
    query_roster: &[(String, u64)],
    opts: ScanOpts,
) -> bool {
    if file.is_temp {
        return true;
    }
    if opts.recent_mtime_guard_secs > 0 {
        let now_secs = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0);
        if now_secs > 0 && now_secs.saturating_sub(file.mtime_secs) < opts.recent_mtime_guard_secs as i64 {
            return true;
        }
    }
    if is_active_battle_matching_roster(roots, query_roster) {
        return true;
    }
    if opts.stability_recheck_ms > 0 {
        std::thread::sleep(Duration::from_millis(opts.stability_recheck_ms));
        if let Ok(meta2) = fs::metadata(&file.path) {
            let (_, mtime_ns2) = meta2.modified().map(system_time_parts).unwrap_or((0, 0));
            if meta2.len() != file.size || mtime_ns2 != file.mtime_ns {
                return true;
            }
        }
    }
    false
}

fn extract_matched_file(
    file: &DiscoveredFile,
    header: &ParsedArenaInfo,
    roots: &[(PathBuf, u8)],
    query_roster: &[(String, u64)],
    query_started_at: i64,
    diagnostics: ScanDiagnostics,
    opts: ScanOpts,
) -> ReplayScanOutcome {
    let replay_path_str = file.path.to_string_lossy().to_string();
    if check_still_writing(file, roots, query_roster, opts) {
        return ReplayScanOutcome::Pending {
            reason: ScanReason::ReplayStillWriting,
            replay_path: Some(replay_path_str),
            file_name: Some(file.file_name.clone()),
            retry_after_ms: 15_000,
            diagnostics,
        };
    }

    // Only treat an incomplete replay (no post-battle block) as terminal when its header
    // timestamp falls within the tight narrow window of the target match. Wide-window matches
    // (up to 6h) can pick up an earlier identical-roster rematch and must not permanently
    // conclude the newer match.
    let is_tight_time_match = query_started_at > 0
        && header.started_at > 0
        && (header.started_at - query_started_at).abs() <= NARROW_WINDOW_SECS;

    let cache_key = (file.path.clone(), file.size, file.mtime_ns);
    {
        let cache = STABLE_NO_RESULTS_CACHE.lock().unwrap();
        if cache.contains(&cache_key) {
            return ReplayScanOutcome::Failed {
                reason: ScanReason::ReplayIncompleteNoResults,
                terminal: is_tight_time_match,
                replay_path: Some(replay_path_str),
                file_name: Some(file.file_name.clone()),
                diagnostics,
            };
        }
    }

    match replay_results::extract_from_file_detailed(&file.path) {
        Ok(Some(res)) => {
            let arena_unique_id = extract_arena_unique_id_str(&res.results);
            let results_json = match serde_json::to_string(&res.results) {
                Ok(s) => s,
                Err(_) => {
                    return ReplayScanOutcome::Failed {
                        reason: ScanReason::ReplayParseError,
                        terminal: false,
                        replay_path: Some(replay_path_str),
                        file_name: Some(file.file_name.clone()),
                        diagnostics,
                    };
                }
            };
            ReplayScanOutcome::Found {
                replay_path: replay_path_str,
                file_name: file.file_name.clone(),
                fingerprint: format!("{}:{}", file.size, file.mtime_ns),
                client_version: res.client_version,
                arena_unique_id,
                replay_header: ReplayHeaderMeta {
                    map_name: header.map_name.clone(),
                    match_group: header.match_group.clone(),
                    started_at: header.started_at,
                },
                results_json,
                diagnostics,
            }
        }
        Ok(None) => {
            let mut cache = STABLE_NO_RESULTS_CACHE.lock().unwrap();
            if cache.len() >= MAX_CACHE_ENTRIES {
                cache.clear();
            }
            cache.insert(cache_key);
            ReplayScanOutcome::Failed {
                reason: ScanReason::ReplayIncompleteNoResults,
                terminal: is_tight_time_match,
                replay_path: Some(replay_path_str),
                file_name: Some(file.file_name.clone()),
                diagnostics,
            }
        }
        Err(ExtractError::SharingViolation(_)) => ReplayScanOutcome::Pending {
            reason: ScanReason::ReplayLocked,
            replay_path: Some(replay_path_str),
            file_name: Some(file.file_name.clone()),
            retry_after_ms: 10_000,
            diagnostics,
        },
        Err(ExtractError::Other(_)) => ReplayScanOutcome::Failed {
            reason: ScanReason::ReplayParseError,
            terminal: false,
            replay_path: Some(replay_path_str),
            file_name: Some(file.file_name.clone()),
            diagnostics,
        },
    }
}

fn scan_replay_for_match_impl(
    game_dir: &Path,
    query: &ReplayMatchQuery,
    opts: ScanOpts,
) -> ReplayScanOutcome {
    let started = Instant::now();
    let empty_diag = |replays_dir: Option<String>| ScanDiagnostics {
        replays_dir,
        dirs_scanned: 0,
        files_seen: 0,
        files_in_window: 0,
        near_misses: vec![],
        elapsed_ms: started.elapsed().as_millis() as u64,
    };

    if reject_unc_or_device_path(&game_dir.to_string_lossy()).is_err() {
        return ReplayScanOutcome::Failed {
            reason: ScanReason::UnsupportedPath,
            terminal: true,
            replay_path: None,
            file_name: None,
            diagnostics: empty_diag(None),
        };
    }

    let inspected = inspect_wows_dir(game_dir, "replay_scan");
    if !inspected.valid {
        return ReplayScanOutcome::Failed {
            reason: ScanReason::WowsPathMissing,
            terminal: true,
            replay_path: None,
            file_name: None,
            diagnostics: empty_diag(None),
        };
    }

    let roots = collect_replay_roots(game_dir);
    let primary_replays_str = inspected.replays_dir.clone();
    if roots.is_empty() {
        let replays_disabled = check_replays_enabled(game_dir) == Some(false);
        return ReplayScanOutcome::Failed {
            reason: if replays_disabled {
                ScanReason::ReplaysDisabled
            } else {
                ScanReason::ReplaysDirMissing
            },
            terminal: replays_disabled,
            replay_path: None,
            file_name: None,
            diagnostics: empty_diag(primary_replays_str),
        };
    }

    let (all_files, dirs_scanned, files_seen) = enumerate_replays_in_roots(&roots);

    let query_roster = normalized_roster_from_entries(&query.roster);
    let mut narrow: Vec<DiscoveredFile> = all_files
        .iter()
        .filter(|f| is_in_narrow_window(f, query.started_at))
        .cloned()
        .collect();
    let has_non_temp_narrow = narrow.iter().any(|f| !f.is_temp);
    let (mut candidates, max_time_diff) = if has_non_temp_narrow {
        (narrow, NARROW_WINDOW_SECS)
    } else {
        let mut wide: Vec<DiscoveredFile> = all_files
            .iter()
            .filter(|f| is_in_wide_window(f, query.started_at))
            .cloned()
            .collect();
        if wide.is_empty() && !narrow.is_empty() {
            wide.append(&mut narrow);
        }
        (wide, WIDE_WINDOW_SECS)
    };

    candidates.sort_by(|a, b| b.mtime_secs.cmp(&a.mtime_secs).then_with(|| b.mtime_ns.cmp(&a.mtime_ns)));
    let files_in_window = candidates.len() as u32;

    let mut full_matches: Vec<(DiscoveredFile, ParsedArenaInfo)> = Vec::new();
    let mut temp_match: Option<DiscoveredFile> = None;
    let mut near_misses: Vec<CandidateInfo> = Vec::new();

    for cand in candidates.into_iter().take(MAX_HEADER_INSPECTS) {
        if cand.is_temp {
            if let Ok(hdr) = read_header_cached(&cand.path, cand.size, cand.mtime_ns) {
                let (failed, _) = evaluate_header(&hdr, query, &query_roster, WIDE_WINDOW_SECS);
                if failed.is_empty() {
                    temp_match = Some(cand);
                }
            }
            continue;
        }
        let Ok(hdr) = read_header_cached(&cand.path, cand.size, cand.mtime_ns) else {
            continue;
        };
        let (failed, overlap) = evaluate_header(&hdr, query, &query_roster, max_time_diff);
        if failed.is_empty() {
            full_matches.push((cand, hdr));
        } else if overlap > 0.0 {
            near_misses.push(CandidateInfo {
                path: cand.path.to_string_lossy().to_string(),
                started_at: hdr.started_at,
                mtime: cand.mtime_secs,
                size: cand.size,
                map_name: hdr.map_name,
                player_name: hdr.player_name,
                roster_overlap: overlap,
                failed_checks: failed,
            });
        }
    }

    near_misses.sort_by(|a, b| {
        b.roster_overlap
            .partial_cmp(&a.roster_overlap)
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    near_misses.truncate(3);

    // Deduplicate identical copies of the same replay across different folders by (size, mtime_ns).
    let mut deduped: Vec<(DiscoveredFile, ParsedArenaInfo)> = Vec::new();
    let mut seen_fp: HashSet<(u64, u128)> = HashSet::new();
    for item in full_matches {
        if seen_fp.insert((item.0.size, item.0.mtime_ns)) {
            deduped.push(item);
        }
    }

    let diag = ScanDiagnostics {
        replays_dir: primary_replays_str,
        dirs_scanned,
        files_seen,
        files_in_window,
        near_misses,
        elapsed_ms: started.elapsed().as_millis() as u64,
    };

    if deduped.len() > 1 {
        return ReplayScanOutcome::Failed {
            reason: ScanReason::AmbiguousCandidates,
            terminal: true,
            replay_path: None,
            file_name: None,
            diagnostics: diag,
        };
    }

    if let Some((matched_file, matched_hdr)) = deduped.into_iter().next() {
        return extract_matched_file(
            &matched_file,
            &matched_hdr,
            &roots,
            &query_roster,
            query.started_at,
            diag,
            opts,
        );
    }

    if let Some(temp) = temp_match {
        return ReplayScanOutcome::Pending {
            reason: ScanReason::ReplayStillWriting,
            replay_path: Some(temp.path.to_string_lossy().to_string()),
            file_name: Some(temp.file_name),
            retry_after_ms: 15_000,
            diagnostics: diag,
        };
    }

    let replays_disabled = check_replays_enabled(game_dir) == Some(false);
    ReplayScanOutcome::Failed {
        reason: if replays_disabled {
            ScanReason::ReplaysDisabled
        } else {
            ScanReason::ReplayNotFound
        },
        terminal: replays_disabled,
        replay_path: None,
        file_name: None,
        diagnostics: diag,
    }
}

fn inspect_replay_for_match_impl(
    file_path: &str,
    query: &ReplayMatchQuery,
    opts: ScanOpts,
) -> ReplayScanOutcome {
    let started = Instant::now();
    let base_diag = |near_misses: Vec<CandidateInfo>| ScanDiagnostics {
        replays_dir: Path::new(file_path)
            .parent()
            .map(|p| p.to_string_lossy().to_string()),
        dirs_scanned: 1,
        files_seen: 1,
        files_in_window: 1,
        near_misses,
        elapsed_ms: started.elapsed().as_millis() as u64,
    };

    let canon = match validate_replay_path(file_path) {
        Ok(p) => p,
        Err(_) => {
            return ReplayScanOutcome::Failed {
                reason: ScanReason::UnsupportedPath,
                terminal: true,
                replay_path: Some(file_path.to_string()),
                file_name: Path::new(file_path)
                    .file_name()
                    .map(|s| s.to_string_lossy().to_string()),
                diagnostics: base_diag(vec![]),
            };
        }
    };

    let file_name = canon
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_default();
    let meta = match fs::metadata(&canon) {
        Ok(m) => m,
        Err(e) if e.raw_os_error() == Some(32) => {
            return ReplayScanOutcome::Pending {
                reason: ScanReason::ReplayLocked,
                replay_path: Some(canon.to_string_lossy().to_string()),
                file_name: Some(file_name),
                retry_after_ms: 10_000,
                diagnostics: base_diag(vec![]),
            };
        }
        Err(_) => {
            return ReplayScanOutcome::Failed {
                reason: ScanReason::ReplayNotFound,
                terminal: false,
                replay_path: Some(canon.to_string_lossy().to_string()),
                file_name: Some(file_name),
                diagnostics: base_diag(vec![]),
            };
        }
    };
    let (mtime_secs, mtime_ns) = meta.modified().map(system_time_parts).unwrap_or((0, 0));
    let discovered = DiscoveredFile {
        path: canon.clone(),
        file_name: file_name.clone(),
        size: meta.len(),
        mtime_secs,
        mtime_ns,
        is_temp: file_name.eq_ignore_ascii_case("temp.wowsreplay"),
    };

    let hdr = match read_header_cached(&canon, discovered.size, discovered.mtime_ns) {
        Ok(h) => h,
        Err(_) => {
            return ReplayScanOutcome::Failed {
                reason: ScanReason::ReplayParseError,
                terminal: false,
                replay_path: Some(canon.to_string_lossy().to_string()),
                file_name: Some(file_name),
                diagnostics: base_diag(vec![]),
            };
        }
    };

    let query_roster = normalized_roster_from_entries(&query.roster);
    let (failed, overlap) = evaluate_header(&hdr, query, &query_roster, WIDE_WINDOW_SECS);
    if !failed.is_empty() {
        let primary_reason = failed[0].clone();
        let miss = CandidateInfo {
            path: canon.to_string_lossy().to_string(),
            started_at: hdr.started_at,
            mtime: discovered.mtime_secs,
            size: discovered.size,
            map_name: hdr.map_name,
            player_name: hdr.player_name,
            roster_overlap: overlap,
            failed_checks: failed,
        };
        return ReplayScanOutcome::Failed {
            reason: primary_reason,
            terminal: true,
            replay_path: Some(canon.to_string_lossy().to_string()),
            file_name: Some(file_name),
            diagnostics: base_diag(vec![miss]),
        };
    }

    // Check the replay's folder plus up to 2 ancestor folders so `replays/tempArenaInfo.json`
    // is still found when the replay resides inside `replays/<version>/` or `replays/<region>/<version>/`.
    let mut roots: Vec<(PathBuf, u8)> = Vec::new();
    let mut cur = canon.parent();
    for _ in 0..3 {
        if let Some(p) = cur {
            roots.push((p.to_path_buf(), 0u8));
            cur = p.parent();
        } else {
            break;
        }
    }
    extract_matched_file(
        &discovered,
        &hdr,
        &roots,
        &query_roster,
        query.started_at,
        base_diag(vec![]),
        opts,
    )
}

pub fn scan_replay_for_match(game_dir: &Path, query: &ReplayMatchQuery) -> ReplayScanOutcome {
    scan_replay_for_match_impl(game_dir, query, ScanOpts::default())
}

pub fn inspect_replay_for_match(file_path: &str, query: &ReplayMatchQuery) -> ReplayScanOutcome {
    inspect_replay_for_match_impl(file_path, query, ScanOpts::default())
}

#[cfg(test)]
mod tests {
    use super::*;
    use blowfish::cipher::{generic_array::GenericArray, BlockEncrypt, KeyInit};
    use blowfish::Blowfish;
    use flate2::write::ZlibEncoder;
    use flate2::Compression;
    use std::io::Write;

    const REPLAY_MAGIC: [u8; 4] = [0x12, 0x32, 0x34, 0x11];
    const REPLAY_KEY: [u8; 16] = [
        0x29, 0xB7, 0xC9, 0x09, 0x38, 0x3F, 0x84, 0x88, 0xFA, 0x98, 0xEC, 0x4E, 0x13, 0x19, 0x79,
        0xFB,
    ];

    fn fast_opts() -> ScanOpts {
        ScanOpts {
            recent_mtime_guard_secs: 0,
            stability_recheck_ms: 0,
        }
    }

    fn make_packet(ptype: u32, payload: &[u8]) -> Vec<u8> {
        let mut p = Vec::new();
        p.extend_from_slice(&(payload.len() as u32).to_le_bytes());
        p.extend_from_slice(&ptype.to_le_bytes());
        p.extend_from_slice(&1.5f32.to_le_bytes());
        p.extend_from_slice(payload);
        p
    }

    fn build_synthetic_replay(
        meta_json: &[u8],
        results_json: Option<&[u8]>,
        block_count: u32,
    ) -> Vec<u8> {
        let mut stream = make_packet(0x08, &[1, 2, 3, 4, 5, 6]);
        if let Some(res) = results_json {
            let mut payload = (res.len() as u32).to_le_bytes().to_vec();
            payload.extend_from_slice(res);
            stream.extend(make_packet(0x22, &payload));
        }

        let mut z = ZlibEncoder::new(Vec::new(), Compression::default());
        z.write_all(&stream).unwrap();
        let mut compressed = z.finish().unwrap();
        while compressed.len() % 8 != 0 {
            compressed.push(0);
        }
        let cipher: Blowfish = Blowfish::new_from_slice(&REPLAY_KEY).unwrap();
        let mut enc = Vec::new();
        let mut prev = [0u8; 8];
        for chunk in compressed.chunks_exact(8) {
            let mut x = [0u8; 8];
            for j in 0..8 {
                x[j] = chunk[j] ^ prev[j];
            }
            prev.copy_from_slice(chunk);
            let mut block = GenericArray::clone_from_slice(&x);
            cipher.encrypt_block(&mut block);
            enc.extend_from_slice(&block);
        }

        let mut out = Vec::new();
        out.extend_from_slice(&REPLAY_MAGIC);
        out.extend_from_slice(&block_count.to_le_bytes());
        out.extend_from_slice(&(meta_json.len() as u32).to_le_bytes());
        out.extend_from_slice(meta_json);
        for _ in 1..block_count {
            out.extend_from_slice(&0u32.to_le_bytes());
        }
        out.extend_from_slice(&[0u8; 8]);
        out.extend_from_slice(&enc);
        out
    }

    fn make_wows_dir() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("WorldOfWarships.exe"), b"stub").unwrap();
        fs::create_dir_all(dir.path().join("replays")).unwrap();
        dir
    }

    fn sample_meta_and_query(now_ts: i64) -> (Vec<u8>, ReplayMatchQuery) {
        let dt_str = Local
            .timestamp_opt(now_ts, 0)
            .single()
            .unwrap()
            .format("%d.%m.%Y %H:%M:%S")
            .to_string();
        let meta = serde_json::json!({
            "clientVersionFromExe": "15,10,0,13533378",
            "mapName": "spaces/15_NE_north",
            "mapDisplayName": "North",
            "matchGroup": "pvp",
            "gameLogic": "Domination",
            "dateTime": dt_str,
            "playerName": "Player_1159465670",
            "vehicles": [
                {"name": "Player_1159465670", "shipId": 4178523856u64, "relation": 0},
                {"name": "EnemyAce", "shipId": 4178524144u64, "relation": 2}
            ]
        });
        let query = ReplayMatchQuery {
            match_id: "m1".to_string(),
            map_name: "spaces/15_NE_north".to_string(),
            match_group: "pvp".to_string(),
            started_at: now_ts,
            self_name: "Player_1159465670".to_string(),
            roster: vec![
                RosterEntry {
                    name: "Player_1159465670".to_string(),
                    ship_id: 4178523856,
                },
                RosterEntry {
                    name: "EnemyAce".to_string(),
                    ship_id: 4178524144,
                },
            ],
        };
        (serde_json::to_vec(&meta).unwrap(), query)
    }

    #[test]
    fn finds_replay_in_flat_replays_dir_without_version_folder_and_preserves_64bit_arena_id() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, query) = sample_meta_and_query(now_ts);
        let results = br#"{"arenaUniqueID":9007199254740993,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        let bytes = build_synthetic_replay(&meta, Some(results), 2);
        // Flat under replays/ (no version folder!)
        fs::write(dir.path().join("replays").join("flat_match.wowsreplay"), bytes).unwrap();

        let out = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        match out {
            ReplayScanOutcome::Found {
                arena_unique_id,
                client_version,
                results_json,
                ..
            } => {
                assert_eq!(arena_unique_id.as_deref(), Some("9007199254740993"));
                assert_eq!(client_version, "15,10,0,13533378");
                assert!(results_json.contains("9007199254740993"));
            }
            other => panic!("expected Found, got {other:?}"),
        }
    }

    #[test]
    fn finds_replay_in_versioned_and_nested_subfolders() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, query) = sample_meta_and_query(now_ts);
        let results = br#"{"arenaUniqueID":42,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        let bytes = build_synthetic_replay(&meta, Some(results), 2);
        let nested = dir.path().join("replays").join("na").join("15.10.0.0");
        fs::create_dir_all(&nested).unwrap();
        fs::write(nested.join("nested.wowsreplay"), bytes).unwrap();

        let out = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(matches!(out, ReplayScanOutcome::Found { .. }), "got {out:?}");
    }

    #[test]
    fn returns_pending_for_temp_replay_and_terminal_for_stable_no_results() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, query) = sample_meta_and_query(now_ts);
        let no_res_bytes = build_synthetic_replay(&meta, None, 1);

        // 1) temp.wowsreplay -> Pending(ReplayStillWriting)
        let temp_path = dir.path().join("replays").join("temp.wowsreplay");
        fs::write(&temp_path, &no_res_bytes).unwrap();
        let out_temp = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(
            matches!(
                out_temp,
                ReplayScanOutcome::Pending {
                    reason: ScanReason::ReplayStillWriting,
                    ..
                }
            ),
            "got {out_temp:?}"
        );
        fs::remove_file(&temp_path).unwrap();

        // 2) Stable named replay with no results packet -> Failed(ReplayIncompleteNoResults, terminal: true)
        fs::write(dir.path().join("replays").join("early_exit.wowsreplay"), &no_res_bytes).unwrap();
        let out_early = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(
            matches!(
                out_early,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::ReplayIncompleteNoResults,
                    terminal: true,
                    ..
                }
            ),
            "got {out_early:?}"
        );
    }

    #[test]
    fn returns_ambiguous_when_two_distinct_replays_match_same_query() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, query) = sample_meta_and_query(now_ts);
        let res1 = br#"{"arenaUniqueID":101,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        let res2 = br#"{"arenaUniqueID":202,"accountDBID":7,"commonList":[1,2,3],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        fs::write(
            dir.path().join("replays").join("a.wowsreplay"),
            build_synthetic_replay(&meta, Some(res1), 2),
        )
        .unwrap();
        fs::write(
            dir.path().join("replays").join("b.wowsreplay"),
            build_synthetic_replay(&meta, Some(res2), 2),
        )
        .unwrap();

        let out = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(
            matches!(
                out,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::AmbiguousCandidates,
                    terminal: true,
                    ..
                }
            ),
            "got {out:?}"
        );
    }

    #[test]
    fn inspect_explicit_file_rejects_wrong_roster() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, mut query) = sample_meta_and_query(now_ts);
        query.roster[1].name = "SomeoneElse".to_string();
        let results = br#"{"arenaUniqueID":101,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        let file = dir.path().join("replays").join("other.wowsreplay");
        fs::write(&file, build_synthetic_replay(&meta, Some(results), 2)).unwrap();

        let out = inspect_replay_for_match_impl(&file.to_string_lossy(), &query, fast_opts());
        assert!(
            matches!(
                out,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::RosterMismatch,
                    terminal: true,
                    ..
                }
            ),
            "got {out:?}"
        );
    }

    #[test]
    fn reports_replays_disabled_when_preferences_xml_turns_off_replays() {
        let dir = make_wows_dir();
        fs::write(
            dir.path().join("preferences.xml"),
            "<root><isReplayEnabled>false</isReplayEnabled></root>",
        )
        .unwrap();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (_, query) = sample_meta_and_query(now_ts);

        let out = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(
            matches!(
                out,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::ReplaysDisabled,
                    terminal: true,
                    ..
                }
            ),
            "got {out:?}"
        );
    }

    #[test]
    fn finds_replay_under_bin_build_replays_and_rejects_mode_mismatch() {
        let dir = tempfile::tempdir().unwrap();
        fs::write(dir.path().join("WorldOfWarships.exe"), b"stub").unwrap();
        let bin_replays = dir.path().join("bin").join("13533378").join("replays");
        fs::create_dir_all(&bin_replays).unwrap();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let (meta, mut query) = sample_meta_and_query(now_ts);
        let results = br#"{"arenaUniqueID":777,"accountDBID":7,"commonList":[],"playersPublicInfo":{"7":[7,"Player_1159465670"]}}"#;
        let file = bin_replays.join("match.wowsreplay");
        fs::write(&file, build_synthetic_replay(&meta, Some(results), 2)).unwrap();

        // Matches via bin/<build>/replays/ even when top-level replays/ is absent
        let ok = scan_replay_for_match_impl(dir.path(), &query, fast_opts());
        assert!(matches!(ok, ReplayScanOutcome::Found { .. }), "got {ok:?}");

        // Rejects incompatible mode (e.g. ranked vs pvp)
        query.match_group = "ranked".to_string();
        let bad = inspect_replay_for_match_impl(&file.to_string_lossy(), &query, fast_opts());
        assert!(
            matches!(
                bad,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::ModeMismatch,
                    terminal: true,
                    ..
                }
            ),
            "got {bad:?}"
        );
    }

    #[test]
    fn windows_verbatim_disk_path_allowed_while_unc_and_device_rejected() {
        assert!(reject_unc_or_device_path(r"\\?\C:\Games\World_of_Warships\replays\a.wowsreplay").is_ok());
        assert!(reject_unc_or_device_path(r"\\?\UNC\server\share\a.wowsreplay").is_err());
        assert!(reject_unc_or_device_path(r"\\server\share\a.wowsreplay").is_err());
        assert!(reject_unc_or_device_path(r"\\.\PhysicalDrive0").is_err());
    }

    #[test]
    fn wide_window_incomplete_rematch_is_not_terminal() {
        let dir = make_wows_dir();
        let now_ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        // Earlier rematch happened 2 hours before the target match with the exact same roster.
        let earlier_ts = now_ts - 2 * 3600;
        let (earlier_meta, _) = sample_meta_and_query(earlier_ts);
        let (_, newer_query) = sample_meta_and_query(now_ts);

        let earlier_prefix = Local
            .timestamp_opt(earlier_ts, 0)
            .single()
            .unwrap()
            .format("%Y%m%d_%H%M%S");
        let file = dir
            .path()
            .join("replays")
            .join(format!("{earlier_prefix}_earlier_rematch.wowsreplay"));
        fs::write(&file, build_synthetic_replay(&earlier_meta, None, 1)).unwrap();

        // Both directory scan (wide fallback) and explicit inspection must NOT return terminal: true
        // for an incomplete file outside the narrow time window.
        let scanned = scan_replay_for_match_impl(dir.path(), &newer_query, fast_opts());
        assert!(
            matches!(
                scanned,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::ReplayIncompleteNoResults,
                    terminal: false,
                    ..
                }
            ),
            "expected non-terminal incomplete rematch on scan, got {scanned:?}"
        );

        let inspected = inspect_replay_for_match_impl(&file.to_string_lossy(), &newer_query, fast_opts());
        assert!(
            matches!(
                inspected,
                ReplayScanOutcome::Failed {
                    reason: ScanReason::ReplayIncompleteNoResults,
                    terminal: false,
                    ..
                }
            ),
            "expected non-terminal incomplete rematch on explicit inspect, got {inspected:?}"
        );
    }
}
