export type Realm = "na" | "eu" | "asia";
export type Lang = "zh" | "en";
export type CurrencyCode = "USD" | "EUR" | "CNY" | "JPY";

export interface ServerMeta {
  name: string;
  version: string;
  api_version?: number;
  registration_mode: "guild_or_invite" | "open";
  discord_oauth_enabled: boolean;
  wg_openid_enabled?: boolean;
  smtp_enabled: boolean;
  supported_realms: Realm[];
  internal_notice: string;
}

export interface AdminSessionItem {
  session_id: string;
  family_id: string;
  device_name: string;
  created_at: number;
  last_used_at: number;
  expires_at: number;
}

export interface AdminAccountItem extends AppAccount {
  auth_methods: Array<"discord" | "email">;
  bindings: WowsBinding[];
  active_sessions: AdminSessionItem[];
  active_sessions_count: number;
}

export interface AdminStatsSummary {
  total_accounts: number;
  pending_accounts: number;
  banned_accounts: number;
  active_sessions: number;
  active_invites: number;
  registration_mode: "guild_or_invite" | "open";
}

export interface AdminAccountsResponse {
  accounts: AdminAccountItem[];
  total: number;
  limit: number;
  offset: number;
  stats: AdminStatsSummary;
}

export interface AdminInviteItem {
  code: string;
  created_by_admin_id: string;
  created_by_name?: string;
  max_uses: number;
  uses_count: number;
  expires_at: number | null;
  revoked_at: number | null;
  created_at: number;
  status: "active" | "revoked" | "expired" | "exhausted";
}

export interface AdminAuditLogItem {
  id: number;
  account_id: string;
  account_display_name: string;
  account_email: string | null;
  account_discord_username: string;
  action: string;
  detail: Record<string, unknown>;
  created_at: number;
}

export interface AppAccount {
  id: string;
  email: string | null;
  email_verified: boolean;
  has_password: boolean;
  display_name: string;
  avatar_url: string;
  discord_linked: boolean;
  discord_user_id: string | null;
  discord_username: string;
  is_approved: boolean;
  is_admin: boolean;
  is_active: boolean;
  created_at: number;
  last_login_at: number;
}

export interface WowsBinding {
  id: number;
  realm: Realm;
  account_id: number;
  nickname: string;
  is_default: boolean;
}

export interface AuthMeResponse {
  account: AppAccount;
  language: Lang;
  preferred_currency?: CurrencyCode;
  preferred_currency_updated_at?: number;
  bindings: WowsBinding[];
}

export interface WowsPathStatus {
  path: string | null;
  valid: boolean;
  replays_dir: string | null;
  replays_enabled: boolean | null;
  detected_realm: Realm | null;
  source: string;
  error: string | null;
  missing_items: string[];
  suggested_path: string | null;
  has_replays_dir: boolean;
}

export interface ParsedArenaInfo {
  map_name: string;
  map_display_name: string;
  match_group: string;
  game_logic: string;
  started_at: number;
  player_name: string;
  vehicles: Array<{ name: string; ship_id: number; relation: number }>;
  source_file: string;
}

export type ExpectedBaselineSource = "wows_numbers_exact" | "tier_class_median" | "prior_fallback";

export type SignalTier =
  | "replay_verified"
  | "api_exact"
  | "api_diluted"
  | "estimated_fallback"
  | "pending"
  | "hidden";

export type PrFocusMode = "impact" | "classic";

export interface ScoreFactorItem {
  key: string; // "base_xp" | "damage" | "frags" | "spotting" | "objectives" | "tanking_survival" | "planes" | "win_adj" (or "X"|"D"|"K"|"S"|"O"|"T"|"A")
  name?: string;
  weight: number;
  ratio: number | null;
  score_contribution?: number;
  contribution?: number;
  raw?: Record<string, number | string | boolean | null>;
  /** Set when the factor was scored neutral (1.0×) because it had no expectation, e.g. a lobby without captures. */
  neutral_reason?: "no_lobby_objectives" | string;
}

export interface ActualBreakdownV2 {
  model_version?: string;
  signal_tier?: SignalTier | string | null;
  expected_source?: ExpectedBaselineSource | string | null;
  expected_damage?: number;
  expected_frags?: number;
  /** Ship utility baselines, unscaled: multiply by `time_factor` like the rating's S / T ratios do. */
  expected_spotting?: number;
  expected_potential?: number;
  /** Single-ship expected de-won Raw XP, unscaled: multiply by `time_factor` (and ×1.5 on win for Base XP). */
  expected_raw_xp?: number | null;
  expected_raw_xp_source?: "ship_empirical" | "ship_vortex" | string | null;
  time_factor?: number;
  /** Replay only: raw XP vs lobby median × class factor (`k_class`). */
  x_lobby?: number;
  k_class?: number;
  classic_pr?: number;
  impact_pr?: number | null;
  composite_ratio?: number;
  win_adjustment?: number;
  raw_xp?: number | null;
  base_xp?: number | null;
  base_xp_team_rank?: number | null;
  base_xp_match_rank?: number | null;
  lobby_median_raw_xp?: number | null;
  team_median_raw_xp?: number | null;
  short_game?: boolean;
  is_afk?: boolean;
  expected_fallback?: boolean;
  factors?: ScoreFactorItem[];
  [key: string]: unknown;
}

export interface RadarPlayer {
  team: "friendly" | "enemy";
  relation: number;
  is_self: boolean;
  is_bot: boolean;
  is_guildmate: boolean;
  account_id: number | null;
  nickname: string;
  clan_tag: string;
  ship_id: number;
  ship_name_zh: string;
  ship_name_en: string;
  ship_tier: number;
  ship_type: string;
  ship_icon: string;
  hidden_profile: boolean;
  last_battle_time: number;
  last_battle_days: number | null;
  account_battles: number | null;
  account_wr: number | null;
  account_pr: number | null;
  account_ship_norm_pr?: number | null;
  weighted_wr: number | null;
  /** Fitted strength on the logit(win rate) scale, 0 = average; null when hidden or unknown. */
  strength?: number | null;
  stats_status?: "ok" | "unavailable" | "retrying" | null;
  stats_retry_at?: number | null;
  ship_battles: number | null;
  ship_wr: number | null;
  ship_avg_damage: number | null;
  ship_pr: number | null;
  /** Ranked matches only: the player's ranked record over all seasons, overall and in this ship. */
  ranked_battles?: number | null;
  ranked_wr?: number | null;
  ranked_ship_battles?: number | null;
  ranked_ship_wr?: number | null;
  ranked_ship_avg_damage?: number | null;
  expected_source?: ExpectedBaselineSource | null;
  predicted_rating: number | null;
  predicted_tier: string;
  predicted_color: string;
  predicted_confidence: string;
  predicted_breakdown: Record<string, unknown>;
  post_status: "pending" | "exact" | "diluted" | "hidden" | "bot" | "unresolved" | "unsupported_mode";
  actual_battles_delta: number;
  actual_damage: number | null;
  actual_frags: number | null;
  actual_xp: number | null;
  actual_base_xp?: number | null;
  actual_raw_xp?: number | null;
  actual_spotting: number | null;
  actual_potential: number | null;
  actual_planes: number | null;
  actual_survived: boolean | null;
  actual_win: boolean | null;
  actual_pr: number | null;
  actual_classic_pr?: number | null;
  actual_impact_pr?: number | null;
  actual_rating: number | null;
  actual_tier: string | null;
  actual_tier_key?: string | null;
  actual_confidence?: string | null;
  actual_color: string | null;
  rating_delta: number | null;
  performance_tag: "overperformer" | "underperformer" | "as_expected" | null;
  highlight_tags: string[];
  signal_tier?: SignalTier | null;
  /** Present when the post-game numbers came from a `.wowsreplay` (exact, single battle). */
  post_source?: "replay" | "wg_api";
  actual_damage_received?: number | null;
  actual_life_time_sec?: number | null;
  actual_max_health?: number | null;
  /** ap / sap / he / secondary / torpedo / fire / flood / ram / depth_charge / aircraft / other */
  actual_damage_breakdown?: Record<string, number> | null;
  actual_shots_main?: number | null;
  actual_hits_main?: number | null;
  actual_shots_torpedo?: number | null;
  actual_hits_torpedo?: number | null;
  actual_capture_points?: number | null;
  actual_dropped_capture_points?: number | null;
  /** Ribbon counts keyed by lower-case ribbon name (citadel, burn, flood, base_capture, ...). */
  actual_ribbons?: Record<string, number> | null;
  actual_breakdown?: ActualBreakdownV2 | null;
  /** Only for squadmates who uploaded their own replay. */
  earned_xp?: number | null;
  earned_credits?: number | null;
  /** Own ship only: free XP and the in-game style economics breakdown. */
  earned_free_xp?: number | null;
  earned_breakdown?: EarnedBreakdown | null;
  /** In-game names for numeric bonus sources (`ITEM:<id>`) in `earned_breakdown`, resolved by the server. */
  earned_source_names?: Record<string, { en: string; zh: string }> | null;
  /** Replay only: damage taken by category (same keys as actual_damage_breakdown). */
  actual_received_damage_breakdown?: Record<string, number> | null;
  /** Replay only: lower bound of HP healed (damage taken − HP actually lost). */
  actual_healed_hp_min?: number | null;
}

export interface EarnedBonusItem {
  /** Sanitized game modifier id, e.g. FIRST_WIN, CLAN_SUPPLY_BONUS, OTHER. */
  source: string;
  bucket: "base" | "mod" | "sse";
  factor: number | null;
  amount: number;
}

export interface EarnedBreakdown {
  /** 0 = none, 1 = Warships premium (legacy), 2 = WoWS premium. */
  premium_type?: number;
  credits?: {
    base: number;
    penalty: number;
    compensation: number;
    enabled: boolean;
    premium_factor: number;
    premium_amount: number;
    bonuses: EarnedBonusItem[];
    costs: { repair: number; ammo: number; camo: number; signals: number; boosters: number };
    repair_discounts: Array<{ source: string; factor: number }>;
    premium_type?: number;
    /** Disabled earnings / bound clamps so the rows always sum to `net`. */
    adjustment?: number;
    net: number;
  };
  xp?: {
    base: number;
    penalty: number;
    enabled: boolean;
    premium_factor: number;
    premium_amount: number;
    bonuses: EarnedBonusItem[];
    premium_type?: number;
    adjustment?: number;
    total: number;
  };
  free_xp?: {
    base: number;
    factor: number;
    enabled: boolean;
    bonuses: EarnedBonusItem[];
    adjustment?: number;
    total: number;
  };
}

export interface TeamAggregate {
  total_players: number;
  observed_count: number;
  hidden_count: number;
  avg_account_wr: number;
  avg_weighted_wr: number;
  avg_battles: number;
  avg_predicted_rating: number | null;
  imputed_predicted_rating: number | null;
  avg_actual_rating: number | null;
  actual_exact_count: number;
}

export interface MatchCoverage {
  total_humans: number;
  exact_count: number;
  diluted_count: number;
  hidden_count: number;
  pending_count: number;
  unresolved_count: number;
  unsupported_mode: boolean;
  coverage_pct: number;
  result_source?: "replay";
  battle_duration_sec?: number;
  replay_attached_at?: number;
  replay_source?: "watcher" | "auto_scan" | "manual" | "squad_shared";
  replay_arena_unique_id?: number | string;
  replay_player_count?: number;
  /** True when the owner's local `.wowsreplay` was confirmed to lack post-battle results (early exit / closed client). */
  local_replay_unavailable?: boolean;
  local_replay_unavailable_reason?: string;
  local_replay_file_name?: string;
  /** Known-ally (guildmate / same-clan) desktop teammates in the same battle who may still upload a shared replay. */
  pending_teammate_replays?: string[];
  /** Total verified friendly desktop teammates in the same battle who may still upload a shared replay. */
  pending_teammate_count?: number;
  /** Unix timestamp (seconds) after which teammate replay waiting automatically concludes. */
  teammate_wait_until?: number | null;
}

export type ScanReason =
  | "wows_path_missing"
  | "replays_dir_missing"
  | "replays_disabled"
  | "unsupported_path"
  | "replay_not_found"
  | "replay_still_writing"
  | "replay_locked"
  | "replay_incomplete_no_results"
  | "replay_parse_error"
  | "roster_mismatch"
  | "self_mismatch"
  | "map_mismatch"
  | "mode_mismatch"
  | "time_mismatch"
  | "ambiguous_candidates";

export interface ReplayMatchQuery {
  match_id: string;
  map_name: string;
  match_group: string;
  started_at: number;
  self_name: string;
  roster: Array<{ name: string; ship_id: number }>;
}

export interface ReplayHeaderMeta {
  map_name: string;
  match_group: string;
  started_at: number;
}

export interface ReplayCandidateInfo {
  path: string;
  started_at: number;
  mtime: number;
  size: number;
  map_name: string;
  player_name: string;
  roster_overlap: number;
  failed_checks: ScanReason[];
}

export interface ScanDiagnostics {
  replays_dir: string | null;
  dirs_scanned: number;
  files_seen: number;
  files_in_window: number;
  near_misses: ReplayCandidateInfo[];
  elapsed_ms: number;
}

export type ReplayScanOutcome =
  | {
      status: "found";
      replay_path: string;
      file_name: string;
      fingerprint: string;
      client_version: string;
      arena_unique_id: string | null;
      replay_header: ReplayHeaderMeta;
      results_json: string;
      diagnostics: ScanDiagnostics;
    }
  | {
      status: "pending";
      reason: ScanReason;
      replay_path: string | null;
      file_name: string | null;
      retry_after_ms: number;
      diagnostics: ScanDiagnostics;
    }
  | {
      status: "failed";
      reason: ScanReason;
      terminal: boolean;
      replay_path: string | null;
      file_name: string | null;
      diagnostics: ScanDiagnostics;
    };

export type ReplayScanErrorCode =
  | "roster_mismatch"
  | "uploader_mismatch"
  | "map_mismatch"
  | "mode_mismatch"
  | "time_mismatch"
  | "arena_conflict"
  | "ambiguous_candidates"
  | "validation_rejected"
  | "corrupt_replay"
  | "no_constants"
  | "quota_exceeded"
  | "unsupported_server"
  | "network_or_server";

export interface ReplayUpgradeDiff {
  newlyExactCount: number;
  unlockedHiddenCount: number;
  undilutedCount: number;
  resolvedPendingCount: number;
  unlockedUnsupportedMode: boolean;
  hasSelfCredits: boolean;
  source: "auto_scan" | "manual" | "file_picker" | "watcher" | "squad_ws";
  upgradedAt: number;
}

export type MatchReplayScanState =
  | { phase: "idle" }
  | { phase: "auto-scanning"; attempt: number; maxAttempts: number; nextRetryAt: number | null }
  | { phase: "manual-scanning" }
  | { phase: "found-and-uploading"; fileName: string; source: "auto_scan" | "manual" | "file_picker" | "watcher" }
  | { phase: "upgraded"; diff: ReplayUpgradeDiff; dismissed: boolean }
  | { phase: "not-found"; reason: ScanReason; scannedFiles: number }
  | {
      phase: "incomplete-replay";
      fileName: string | null;
      filePath: string | null;
      awaitingBattleEnd: boolean;
      stillWriting?: boolean;
      waitingTeammates?: string[];
      waitingCount?: number;
      waitUntil?: number | null;
    }
  | { phase: "path-not-configured"; reason: "no_path" | "invalid_path" | "browser_runtime" }
  | { phase: "error"; code: ReplayScanErrorCode; detail?: string };

/** Pre-match forecast for random and ranked battles, from the friendly side. */
export interface WinEstimate {
  model_version: string;
  /** Only some players' stats have loaded so far. */
  preliminary: boolean;
  /** 0..1, including the player's own strength. */
  win_probability: number;
  /** -100..100, matchmaking alone (own strength replaced by an average player). */
  room_score: number;
  /** Percentage points; null when the player's own stats are unknown. */
  self_contribution: number | null;
  damage_state: "needed" | "stretch" | "favoured" | "out_of_reach" | "unavailable";
  damage_target: number | null;
  damage_goal: number | null;
  /** Hidden or unavailable players, counted as average. */
  unknown_count: number;
}

export interface LiveMatch {
  id: string;
  realm: Realm;
  map_name: string;
  map_display_name: string;
  match_group: string;
  game_logic: string;
  started_at: number;
  ended_at: number | null;
  status: "live" | "post_pending" | "completed" | "partial" | "unsupported_mode";
  outcome: "win" | "loss" | "draw" | "unknown";
  rating_model_version: string;
  coverage: MatchCoverage;
  summary: {
    friendly: TeamAggregate;
    enemy: TeamAggregate;
    rating_diff: number;
    edge: "strong_friendly" | "slight_friendly" | "even" | "slight_enemy" | "strong_enemy";
    briefing_zh: string;
    briefing_en: string;
    /** Absent on older servers, null when the battle cannot be estimated. */
    win_estimate?: WinEstimate | null;
  };
  players: RadarPlayer[];
  /** Match detail only: who sank when, from the replay. Null or absent when unknown. */
  sinkings?: Array<{ t: number; victim_account_id: number | null; killer_account_id: number | null }> | null;
}

export interface MatchSummaryItem {
  id: string;
  realm: Realm;
  map_name: string;
  map_display_name: string;
  match_group: string;
  started_at: number;
  ended_at: number | null;
  status: string;
  outcome: string;
  coverage: MatchCoverage;
  summary: LiveMatch["summary"];
  player_count: number;
  self_ship_tier?: number;
  self_ship_name_zh?: string;
  self_ship_name_en?: string;
  self_actual_rating?: number | null;
  self_actual_color?: string | null;
}

export interface LogEntry {
  time: string;
  message: string;
}

export interface PostGameSummaryClaim {
  text: string;
  fact_refs: string[];
}

export interface PostGameAISummary {
  headline: string;
  summary: string;
  claims: PostGameSummaryClaim[];
  /** Legacy (prompt < v3.2) only; never rendered. */
  role_fit?: {
    verdict: "exemplary" | "solid" | "mixed" | "off_role";
    note: string;
  };
  /** Legacy (prompt <= v2.1) only; never rendered. */
  coaching_tip?: string;
  tone: "positive" | "neutral" | "negative";
}

export interface PostGameSummaryResponse {
  match_id: string;
  battle_key: string;
  account_db_id: number;
  lang: Lang;
  data_tier: "replay_timeline" | "replay_results" | "wg_api_exact" | "wg_api_diluted";
  input_revision: string;
  status: "ready" | "pending" | "unavailable" | "failed_cooldown";
  generator_kind: "llm" | "deterministic_v2" | "none";
  model_id: string;
  llm_enabled?: boolean;
  summary: PostGameAISummary | null;
  verified_tags: string[];
  ship_profile: Record<string, unknown>;
  evidence: Array<Record<string, unknown>>;
  hp_curve?: Array<{ t_ms: number; hp: number }>;
  /** Admin force regenerate accepted (a new generation lease was claimed). */
  regenerating?: boolean;
  /** Served from a review saved under an earlier revision / prompt / model (saved reviews are permanent). */
  stored?: boolean;
}

// ---------------- Admin console analytics ----------------
export type AdminWindow = "24h" | "7d" | "30d" | "90d" | "365d" | "all";

export interface AdminScope {
  account_id: string;
  binding_owner_id: string;
  label: string;
  bindings: Array<{ realm: string; account_id: number; nickname: string }>;
}

export interface AdminOverviewKpis {
  session_activity: number;
  matches: number;
  finished_matches: number;
  replay_matches: number;
  replay_attach_rate: number | null;
  ai_ready: number;
  ai_failed: number;
  ai_pending: number;
  ai_fallback_state_ratio: number | null;
  new_accounts: number;
}

export interface AdminOverviewDay {
  day: number;
  by_realm: Record<string, number>;
  matches: number;
  finished: number;
  replay: number;
  replay_attach_rate: number | null;
  ai_ready: number;
  ai_failed: number;
}

export interface AdminOverviewResponse {
  window: AdminWindow;
  since: number;
  until: number;
  scope: AdminScope | null;
  /** Series bucket width in seconds: 86400 (daily) or a multiple of a week for long windows. */
  bucket_sec?: number;
  /** `previous` is null for the all-time window (no comparison period). */
  kpis: { current: AdminOverviewKpis; previous: AdminOverviewKpis | null };
  series: AdminOverviewDay[];
  wg_auth: { active: number; expiring_7d: number };
  postgame_backlog: number;
  db_bytes: number;
  health: {
    process_local: boolean;
    llm: { enabled: boolean; model: string; circuit_open: boolean; consecutive_failures: number };
    worker?: string | null;
    discord?: string | null;
  };
}

export interface AdminPlayerItem {
  account_id: string;
  display_name: string;
  email: string | null;
  discord_username: string;
  is_active: boolean;
  is_approved: boolean;
  bindings: Array<{ realm: string; account_id: number; nickname: string }>;
  matches_count: number;
  last_match_at: number | null;
}

export interface AdminPlayerStats {
  account: {
    account_id: string;
    display_name: string;
    email: string | null;
    discord_username: string;
    is_active: boolean;
    is_approved: boolean;
    created_at: number;
    last_login_at: number;
  };
  bindings: Array<{ realm: string; account_id: number; nickname: string }>;
  window: AdminWindow;
  /** Rating-trend bucket width in seconds (daily, or whole weeks for long windows). */
  bucket_sec?: number;
  truncated: boolean;
  battles: number;
  wins: number;
  known_outcomes: number;
  win_rate: number | null;
  avg_rating: number | null;
  avg_impact_pr: number | null;
  avg_damage: number | null;
  replay_coverage: number | null;
  rating_trend: Array<{ day: number; avg_rating: number | null; battles: number }>;
  by_class: Record<string, { count: number; avg_rating: number | null }>;
  top_ships: Array<{
    ship_id: number;
    name_en: string | null;
    name_zh: string | null;
    tier: number | null;
    ship_type: string | null;
    count: number;
    avg_rating: number | null;
    win_rate: number | null;
  }>;
  ai: { ready: number; failed: number; pending: number; admin_regenerations: number };
  sessions: { active: number; last_used_at: number | null; devices: string[] };
}

export interface AdminPlayerMatch {
  match_id: string;
  started_at: number;
  realm: string;
  map: string;
  status: string;
  outcome: string;
  ship_name_en: string | null;
  ship_name_zh: string | null;
  tier: number | null;
  ship_type: string | null;
  post_status: string | null;
  rating: number | null;
  rating_color: string | null;
  damage: number | null;
  frags: number | null;
  impact_pr: number | null;
  replay: boolean;
  ai_status: "ready" | "failed" | "pending" | null;
}

export interface AdminPlayerMatchesResponse {
  matches: AdminPlayerMatch[];
  next_cursor: { before_started: number; before_id: string } | null;
}

export type RatingFactorKey = "X" | "D" | "K" | "S" | "O" | "T" | "A";

export interface AdminRatingDist {
  count: number;
  mean: number | null;
  median: number | null;
  p10: number | null;
  p90: number | null;
  histogram: number[];
}

export interface AdminCalibrationResponse {
  days: number;
  account_id: string | null;
  since: number;
  until: number;
  truncated: boolean;
  overall: AdminRatingDist;
  by_class: Record<string, AdminRatingDist>;
  by_class_tier: Array<AdminRatingDist & { ship_type: string; signal_tier: string }>;
  expected_source_mix: Record<string, number>;
  factor_keys: RatingFactorKey[];
  current_weights: Record<string, Record<RatingFactorKey, number>>;
}

export interface AdminWhatIfResponse {
  approximate: boolean;
  days: number;
  account_id: string | null;
  truncated: boolean;
  unsupported_rows: number;
  /** Rows left with no usable weight under the candidate (excluded). */
  unusable_rows: number;
  /** Rows rated by an earlier model revision (excluded from the comparison). */
  incompatible_rows: number;
  skipped_rows: number;
  by_class: Record<
    string,
    {
      count: number;
      current_mean: number;
      candidate_mean: number;
      current_median: number | null;
      candidate_median: number | null;
      delta_histogram: Record<string, number>;
    }
  >;
}
