# Post-Game Summary v2: Deep Replay Telemetry, Ship-Aware Analysis & Local LLM Synthesis

> **Status:** Reviewed design with a revised HP timeline proposal.
>
> **Target Systems:** Desktop Client (Tauri/Rust + React/TS), Backend API/Workers (Python/FastAPI/SQLite/Honker), Discord Post-Game Cards, LiteLLM Gateway (`https://llm.edwardcheng.net/v1` → `qwen3.8-flash-next` on `lab-4090`)

---

## 1. Problem Statement & Root-Cause Diagnosis

Auditing the current post-game pipeline across the desktop client and backend reveals four concrete structural gaps:

1. **Static template stitching over 5 flat metrics** ([postgameComments.ts](../desktop/src/lib/postgameComments.ts)):
   - `composeComment()` stitches one line each from `OPENERS`, `TAG_LINES`, `SHIP_LINES`, and `CLOSERS` via FNV-1a hash and interpolates only `{ship}`, `{dmg}`, `{frags}`, `{spot}`, and `{bxp}`.
   - While high-carry games have a `protectedHighCarry` guard (`postgameComments.ts:113`), ordinary games still randomly flip `shipTone` 1/3 of the time (`hash(seed:mix) % 3 === 0`), producing jarring tonal shifts.
2. **Ship-class blindness** ([commentBank/index.ts](../desktop/src/lib/commentBank/index.ts), [wg_api.py](../src/wows_bot/clients/wg_api.py)):
   - `encyclopedia_ships` stores only `ship_id, name_en, name_zh, tier, ship_type, nation, is_premium, is_special, icon_*` (plus raw Vortex tags in `encyclopedia_ship_tags`).
   - `SHIP_LINES` branches only on the 5 coarse classes (`Destroyer`, `Cruiser`, `Battleship`, `AirCarrier`, `Submarine`). A *Minotaur* (AP-only fragile smoke/radar CL), *Napoli* (SAP secondary tanky CA), *Shimakaze* (stealth torp DD), *Marceau* (open-water gunboat DD), *Halland* (no-smoke AA/torp DD), and *Schlieffen* (secondary brawler BB) all get generic class clichés that frequently contradict what the ship can actually do.
3. **Rich battle-results data already uploaded is discarded** ([replay_results.py](../src/wows_bot/services/replay_results.py)):
   - `KEEP_KEYS` drops `CLIENT_VEH_INTERACTION_DETAILS`, `DEATH_REASONS`, `FINISH_REASONS`, and `CONSUMABLE_IDS` from `padtrack/wows-constants`.
   - `normalize_results()` iterates `ppi.values()` and drops the vehicle-ID keys, ignores `interactions`, collapses `agro_art / agro_tpd / agro_air / agro_dbomb` into a single `potential` integer, and collapses `received_damage_*` into a single `damage_received` integer.
   - `killer_veh_id`, `killer_weapon`, `received_hits_*`, `received_module_crits_*`, kill-order / `team_alive_curve` (derivable from every player's `life_time_sec` + `is_alive`), and lower-bound healing (`healed_hp_min`) are never extracted.
4. **Chronological battle telemetry is thrown away during replay extraction** ([replay_results.rs](../desktop/src-tauri/src/replay_results.rs)):
   - `extract_from_bytes()` already decrypts (Blowfish-ECB + XOR chain) and zlib-decompresses the `.wowsreplay` packet stream into memory, then scans only for `playersPublicInfo` and discards every timestamped packet (`clock: f32`).
   - Without packet-level HP/agro curves, the system cannot distinguish **getting devstruck (100% → 0% HP in <10s)** from **sustained 14-minute attrition with 4 Repair Parties**, nor can it tell **when** damage or potential damage occurred or **which consumables** (e.g., Radar vs Smoke on *Minotaur*) were equipped.

---

## 2. Architecture Overview

The architecture strictly separates **deterministic ground truth** from **natural-language synthesis** so `qwen3.8-flash-next` never invents statistics, never misunderstands a ship's actual loadout, never causes replay-upload conflicts, and never blocks the UI when the GPU is cold or offline.

```mermaid
flowchart TD
    A[".wowsreplay (Desktop Rust)"] --> B["Tier A: Battle-Results JSON<br/>POST /api/v1/radar/matches/:id/replay-results"]
    A -. "Separate, time-boxed step<br/>after Tier A succeeds" .-> C["Tier B-lite (Arena Loadout) &<br/>Tier B (CombatTimelineV1)<br/>POST /api/v1/radar/matches/:id/replay-timeline"]
    B --> D["Backend Normalizer v5<br/>(Frozen v4 Fingerprint + Perspective Storage)"]
    C --> D2["Server-Side Timeline Verifier<br/>(Cross-check vs Tier A, Uploader-Only)"]
    E["Curated Archetype Overrides +<br/>WG Encyclopedia + Vortex + Arena Loadout"] --> F["ShipProfile Resolver<br/>(Capabilities, Anti-Capabilities, Loadout)"]
    D --> G["Deterministic Combat Analyzer<br/>MatchFactSheet (Evidence IDs) + Canonical Tags"]
    D2 --> G
    F --> G
    G --> H["Honker Queue: wows_ai_summary<br/>(Atomic Leased Claim Row + Revision Check)"]
    H --> I{"LLM Enabled &<br/>Not Diluted?"}
    I -->|Yes| J["LiteLLM Client<br/>https://llm.edwardcheng.net/v1<br/>Model: qwen3.8-flash-next"]
    J --> K["Evidence-Ref Grounding Gate<br/>(Numeric + Time + Lexicon + Negation)"]
    K -->|Pass| L["SQLite Cache: match_ai_summaries<br/>(CAS on input_revision + lease_token)"]
    K -->|Fail / Timeout / Circuit Open| M["Ship-Aware Deterministic Summary v2<br/>(+ Cooldown on Transient Failure)"]
    I -->|No| M
    L --> N["WS Invalidation (radar.summary_ready)<br/>+ GET .../summary Poll Fallback"]
    M --> N
```

### Core Engineering Invariants
1. **Tier A never fails because of Tier B**: Tier B (packet-stream timeline) is extracted and uploaded in a **separate, time-boxed post-upload step** (`POST /api/v1/radar/matches/{match_id}/replay-timeline`), never inline inside `extract_from_bytes()` or `EXTRACT_BUFFER_LOCK`, and never risking the 4 MiB body cap on `replay-results`.
2. **Zero squadmate 409 conflicts**: `canonical_public_fingerprint()` is **frozen to an explicit v4 field allowlist**. Perspective-dependent data (`interactions` if uploader-scoped, and Tier B timelines) is stored per-uploader and merged as a union.
3. **Never trust the desktop client**: Tier B timelines are re-validated server-side against stored Tier A totals (`damage`, `remained_hp`, `max_health`, `duration_sec`) and strictly scoped to the uploader's own perspective.
4. **Single source of truth for tags**: Canonical tags are computed server-side (using per-ship/tier percentiles from `get_ship_population_baselines()`) so UI pills and LLM text never disagree.
5. **Non-blocking, cold-start tolerant LLM execution**: `lab-4090` Strata `v0.2.24` unloads idle models after `ttl: 3600` (1 hour). Warm requests finish in **~2–4s**, while cold-start requests take **~60–70s** (measured `68.09s`). The UI renders scores, deterministic tags, and Ship-Aware Summary v2 **immediately**; LLM synthesis runs asynchronously in a dedicated `wows_ai_summary` honker queue with a cold-start-safe timeout (`90s`), a 5-minute queue staleness deadline, and **no keepalive polling** (`LLM_KEEPALIVE_INTERVAL_SECONDS=0`).

---

## 3. Data Extraction Plan & Honesty Matrix

### 3.1 Verified Data Availability Matrix

| Question | Tier A: Battle-Results JSON (`wows-constants`) | Tier B-lite / Tier B: Packet Stream (Rust) | Tier C: WG API Diff |
| :--- | :--- | :--- | :--- |
| **How I dealt damage** (AP/HE/SAP/Torp/Fire/Flood/Sec/Air/ASW) | Exact totals + per-victim split (`interactions`, subject to Phase 0 verification) | Cumulative `receiveDamageStat` counter updates bucketed over time (cadence timestamps, not individual hit times) | Total damage only |
| **Who I dealt damage to & killed** | Exact per-enemy ship/vehicle matrix (`CLIENT_VEH_INTERACTION_DETAILS`), joined via `vehicle_id` | Kill timestamps via `receiveVehicleDeath` | Total frags only |
| **Match kill feed, death order, first blood, `team_alive_curve`** | **Exact in Tier A!** Derived from every player's `life_time_sec`, `is_alive`, `killer_veh_id`, `killer_weapon` | Redundant (Tier A already gives full match coverage) | Not available |
| **How I got damaged & who killed me** | Exact `received_damage_*` by weapon, `killer_veh_id`, `killer_weapon` (`DEATH_REASONS`). Per-attacker matrix available **only if Phase 0 confirms `interactions` is populated for all players** | Self `health` updates carry **no attacker ID**; only `receiveVehicleDeath` attributes the killing blow | Survived boolean only |
| **Sustained HP loss & DoT pressure (continuous fire / flood)** | End-state HP + exact `received_damage_fire` & `received_damage_flood` totals | Timestamped self HP + DoT status/tick intervals identify `sustained_hp_loss`, `dot_pressure` episodes (continuous fire/flood duration, HP burned/flooded, whether DCP extinguished or was on cooldown), heals, and fatal bursts. | Survived boolean only |
| **Airstrikes & submarine homing/sonar torpedoes** | **Exact sub-channels in Tier A!** `received_damage_tpd_alter` (sub acoustic/homing torps) vs `tpd_normal`/`tpd_deep`; `received_damage_bomb_airsupport` (Dutch HE airstrike) vs CV `bomb`/`tbomb`/`rocket`/`skip`; `received_damage_adbomb` (ASW airstrike); `received_damage_sea_mine`. | Timestamped `sudden_hp_drop` / `threat_hit` markers (`airstrike_hit`, `sub_homing_torp_hit`, `sonar_ping_received`, `citadel_hit`, `torpedo_hit`) when verified by replay events — retained separately even inside longer attrition windows. | Not available |
| **Chasing or being chased** | No movement history | A sustained HP loss segment identifies the window to investigate. Directional pursuit requires a separate position/heading track for self and a consistently observed opponent. | Not available |
| **Healing & effective tanking** | **Lower bound (`healed_hp_min`)**: `max(0, damage_received - (max_health - remained_hp))` (never labeled exact; excludes building/shield damage) | Exact HP recovery spikes + Repair Party activation timestamps | Not available |
| **Potential damage source & timing** | **Exact by weapon category**: `agro_art`, `agro_tpd`, `agro_air`, `agro_dbomb` | Time-bucketed `agro_*` counter deltas over the match | `art_agro + torpedo_agro` total |
| **Which specific enemy caused missed-shell potential damage** | **Not recorded by WoWS** | **Not directly recorded by WoWS** (`agro` packets carry no attacker ID) | Not available |
| **Actual ship consumables equipped (e.g., Radar vs Smoke Minotaur)** | Not in battle-results JSON | **Exact (Tier B-lite)**: extracted from replay arena-state ship config (cheap, no full packet timeline required) | Not available |
| **How the match ended** | Exact `win_type_id` mapped via `FINISH_REASONS` | Redundant | Win/Loss only |

---

### 3.2 Phase 0: Pre-Implementation Evidence Gate (Mandatory Before Coding)

Before writing Phase 1 code, collect and commit trimmed test fixtures from **3 real replays** (two squadmates in the same PvP match + one Co-op/Operations match with bots) to verify:
1. **`interactions` coverage & key space**: Confirm whether `playersPublicInfo[veh_id][interactions]` is populated for **every** player in the match or **uploader-only**, confirm keys are `vehicle_id` (matching `ppi` dict keys and `killer_veh_id`), and confirm column alignment with `CLIENT_VEH_INTERACTION_DETAILS`.
2. **Double-counting audit on `interactions`**: Verify that `_avia`/`_alt`/`_airsupport` and `damage_dbomb_airsupport ↔ damage_adbomb` alias deduplication makes `sum(per_target_damage) == player.damage` (within rounding tolerance after excluding team/building damage).
3. **Tier B feasibility spike**: Prototype `wows-toolkit` (`wows-replays` + `wowsunpack`) reading `entities.xml` / `alias.xml` / `.def` files from the user's local WoWS install on one current build. Measure:
   - Windows installer binary size delta,
   - Peak memory during parse,
   - p95 parse latency on a 25 MB replay,
   - Timestamp precision and cadence of self `health`, `receiveDamageStat`, and `agro` updates. Check whether unchanged HP produces updates, how continuity can be established, and whether timestamped incoming torpedo/citadel events can be matched to self HP with a stable event ID or a fixture-verified join.
   - Include fixtures with drawn-out HP loss, a large isolated hit, a heal during attrition, and a decoder gap. Use a short annotated fixture alongside the real replays if the real samples lack one of these cases.

---

### 3.3 Tier A: Battle-Results Deep Extraction (`NORMALIZATION_VERSION = 5`)

Changes in [src/wows_bot/services/replay_results.py](../src/wows_bot/services/replay_results.py):

1. **Versioned Constants Cache & Strict Validation**:
   - Bump disk cache directory to `cache_dir/v2/{build}.json` (so stale v1 trimmed files on disk never silently disable Tier A enrichment!).
   - Extend `KEEP_KEYS` to retain `CLIENT_VEH_INTERACTION_DETAILS`, `DEATH_REASONS`, `FINISH_REASONS`, and `CONSUMABLE_IDS`.
   - Strengthen `_is_valid_constants()`: validate `CLIENT_VEH_INTERACTION_DETAILS` is a list of strings matching `^[A-Za-z0-9_]{1,64}$`, and map `DEATH_REASONS` / `FINISH_REASONS` IDs strictly through a **local server-side enum allowlist** before they ever touch prompts or UI.
2. **Freeze Public Fingerprint & Safe Squadmate Merge**:
   - Refactor `canonical_public_fingerprint()` to hash an **explicit v4 field allowlist** only — never the entire player dict!
   - Add `V5_PLAYER_BACKFILL_FIELDS` and provenance-aware merging in `merge_results()` / `_backfill_newer_normalization()` so v1–v4 ↔ v5 (and sparse v5 → complete v5) merges always converge without HTTP 409 conflicts while preserving per-uploader `private` earnings.
   - Store perspective-dependent data (such as uploader-only `interactions` if Phase 0 shows perspective variance) under `perspectives: {str(uploader_db_id): {...}}`, merged as a union.
3. **Retain `vehicle_id` & Extract Tier A Combat Telemetry**:
   - Preserve each `ppi` dict key as `vehicle_id` on every normalized player row (never colliding on bot `account_db_id <= 0`).
   - Extract per-player fields (stored once in `radar_replay_results`, **NOT** bloated into every owner's `live_matches.players_json`):
     - `potential_breakdown`: `{"artillery": agro_art, "torpedo": agro_tpd, "aircraft": agro_air, "depth_charge": agro_dbomb}`
     - `received_damage_breakdown`: categorized via `_received_damage_keys()` (`ap`, `sap`, `he`, `secondary`, `torpedo`, `fire`, `flood`, `ram`, `depth_charge`, `aircraft`, `other`) **plus non-double-counted threat sub-channels** so the analyzer & LLM see the exact source without inflating total `damage_received`:
       - `torpedo_subtypes`: `surface_torp` (`received_damage_tpd_normal`), `deepwater_torp` (`received_damage_tpd_deep`), **`sub_homing_torp` (`received_damage_tpd_alter`)**
       - `air_subtypes`: **`dutch_airstrike` (`received_damage_bomb_airsupport`)**, **`asw_airstrike` (`received_damage_adbomb`)**, `cv_aircraft` (CV `bomb`/`tbomb`/`rocket`/`skip` minus `_airsupport` rollups)
       - `dot_totals`: `fire` (`received_damage_fire`), `flood` (`received_damage_flood`), `sea_mine` (`received_damage_sea_mine`)
     - `healed_hp_min`: `max(0, damage_received - (max_health - remained_hp))` (explicit lower bound)
     - `killer_veh_id` & `killer_weapon` (local enum mapped from `DEATH_REASONS`)
     - `received_module_crits` / `received_module_breaks` compact summary
     - `interactions_dealt`: **sparse non-zero directed edges only** (validated against `player.damage` with `_is_rolled_up_variant()` deduplication; if interaction sum check fails, reject **only** the interactions block, never the replay upload!). Compute `damage_by_target_class` over all validated edges, and truncate UI display lists to the top 8 targets. Derive incoming attackers on read if N×N is populated.
   - Extract **match-level Tier A timeline** (zero packet parsing required!):
     - `kill_feed`: ordered list of `{t: life_time_sec, victim_veh_id, victim_team_id, killer_veh_id, weapon}`
     - `first_blood`: earliest death event
     - `team_alive_curve`: alive count per team at every death timestamp (enabling `early_collapse_victim` in Phase 1!)
     - `battle_context.finish_reason`: local enum mapped from `FINISH_REASONS`.

---

### 3.4 Tier B-lite & Tier B: Separate Packet-Stream Timeline Upload

New module `desktop/src-tauri/src/replay_timeline.rs` (invoked **after** Tier A `replay-results` upload succeeds, outside `EXTRACT_BUFFER_LOCK`):

1. **Tier B-lite (Arena-State Loadout — Low Risk, High Value)**:
   - Parses the replay's initial arena-state packet (Python pickle payload) to extract the uploader's (and teammates') equipped **consumables** (e.g., `smoke` vs `radar` on *Minotaur*, `hydro` vs `dfaa`, `speed_boost`, `reload_booster`).
   - Directly solves the Radar-vs-Smoke ambiguity!
2. **Tier B (`CombatTimelineV1` — Phased Rollout)**:
   - Uses `wows-toolkit` (`wows-replays` + `wowsunpack`) reading entity specs (`entities.xml`, `alias.xml`, `.def`) from the user's local WoWS install directory (which the desktop app already detects in `wows.rs`).
   - **Incremental signal delivery**:
     - Milestone 1 (required): Extract self HP changes, consumable timestamps (including DCP & Repair Party), and verified threat/status events. Upload a compact `self_hp_curve` with replay-relative integer milliseconds, observed HP, and explicit contiguous decode intervals. Preserve the first and last observed HP, both sides of sudden drops and heals, death, and interval boundaries. Compact ordinary runs using first, last, minimum, and maximum points in 10-second buckets, keeping their observed timestamps and enough checkpoints to establish a sustained pattern. A flat stretch in an otherwise continuous event-driven stream represents unchanged HP. A decoder gap represents unknown HP.
     - Derive `sustained_hp_loss`, `dot_pressure`, and `sudden_hp_drop` server-side from the compact curve + verified event markers:
       - **`sustained_hp_loss`**: Seed with a ≥2-minute contiguous window, HP loss across at least half its 10-second buckets, and net loss ≥25% of max HP after subtracting abrupt drops. Preserve gross loss, recovered HP, and net loss separately so a Repair Party cannot erase a period of pressure.
       - **`dot_pressure` (continuous fire / flood)**: Capture sustained fire or flood episodes (start/end time, duration, HP lost to fire/flood, whether DCP was active/cooldown, and overlapping multi-fire/flood stacks) when replay status/damage packets verify them; fall back to Tier A `received_damage_fire` / `received_damage_flood` share (e.g., ≥25% of max HP lost to fire/flood) when packet-level status is absent.
       - **`sudden_hp_drop` & verified threat hits**: Seed the abrupt detector with a ≥20% max-HP loss within 2 seconds, plus any independently verified **citadel**, **torpedo**, **submarine homing/sonar torpedo** (with preceding sonar ping if observed), or **airstrike** (Dutch HE / ASW / CV) impact. Group rapid consecutive samples into one event, exclude its loss from the sustained portion, and retain the existing fatal-burst threshold of ≥75% max HP within 10 seconds ending in death. Tune thresholds and check compaction against full-resolution reference detections in Phase 0.
     - A trace that falls from 70,000 to 10,000 HP over five minutes across many updates produces a sustained-loss fact with start/end time, endpoint HP, and duration. A drop of the same size in one update produces a sudden-drop fact. A verified torpedo, sub homing torp, airstrike, or citadel gets its own marker even when it occurs inside a longer attrition window. Keep the marker unattributed when the replay provides only the HP change.
     - Milestone 2 (after Phase 0 cadence verification): Time-bucketed (60s) `self_damage_buckets` (`dealt`, `received`, `pot_art`, `pot_tpd`, `pot_air`, `pot_dbomb`).
     - Follow-up if position/heading samples are sufficiently complete: align relative distance, heading, and speed for self and one consistently observed opponent over the HP-loss window. Require a fixture-verified sustained following pattern before emitting `pursuit_direction` (`chasing` or `being_chased`). Overlapping contacts, intermittent visibility, and missing motion evidence leave direction unknown.
   - **Hard Safety Caps**:
     - Dedicated endpoint: `POST /api/v1/radar/matches/{match_id}/replay-timeline` (registered in `app.py` body-cap middleware with a strict **128 KiB** cap; serialized payload target **< 24 KiB**).
     - Client measures serialized UTF-8 size before sending; malformed or oversized timelines are dropped cleanly without affecting Tier A.
     - Keep `Cargo.toml` unwinding panics (no `panic = "abort"`), bound packet iteration work/allocations, and enforce a wall-clock timeout in the Rust task.
3. **Server-Side Cross-Validation (Mandatory)**:
   - Re-verify every uploaded `CombatTimelineV1` against the stored Tier A row:
     - Require strictly ordered HP timestamps in `0 <= t_ms <= (duration_sec + 30) * 1000`, bounded arrays, coherent decode intervals, and `0 <= hp <= max_health * 1.05`. Coalesce same-timestamp changes deterministically while preserving the extrema needed to calculate losses and recovery.
     - Validate each signal **independently**: `hp_curve_valid` (`final_hp` agrees with `remained_hp` / `is_alive`), `damage_buckets_valid` (bucket sum within ±15% of Tier A `damage`), `agro_buckets_valid` (bucket sum within ±15% of Tier A `potential`).
     - Recompute HP facts from accepted points and covered intervals. Check observed death against Tier A life time, and exclude incomplete tails from final-HP and death claims. Never infer HP loss across a decoder gap. Validate attribution separately from the HP curve. Tier A totals and killer weapon cannot attribute intermediate drops.
     - Reject invalid signals individually (setting `signal_flags`) so a valid damage total never certifies a broken HP curve.
     - Store in dedicated table `radar_replay_timelines(roster_key, arena_unique_id, uploader_account_db_id, owner_account_id, timeline_json, signal_flags_json, updated_at)` — strictly bound to the uploader's perspective, never applied to other players.

---

## 4. Ship Capability & Archetype Knowledge Base (`ShipProfile`)

Because WG's `/encyclopedia/ships/` `default_profile` reflects **stock hulls/modules only**, omits consumables, and omits Vortex-only newest ships, our `ShipProfile` resolver treats **curated overrides + Tier B-lite arena loadout** as first-class inputs:

### 4.1 Three-Layer Resolution (`src/wows_bot/services/ship_profiles.py`)

1. **Layer 1 — Automated Base Specs (WG `default_profile` + Vortex tags)**:
   - Synced in SQLite (`ship_profiles`, additive Schema v11) alongside encyclopedia refresh: HP, speed, concealment, gun caliber/range/reload, HE/AP presence, torpedo presence/range, secondary range, AA rating, Vortex tags.
2. **Layer 2 — Curated Archetype & Line Overrides (`src/wows_bot/resources/ship_archetypes_overrides.json` — Load-Bearing)**:
   - Line-level defaults (e.g., `uk_cl_minotaur_line`, `de_bc_schlieffen_line`, `eu_dd_halland_line`, `it_ca_venezia_line`, `nl_ca_gouden_line`, `fr_dd_marceau_line`) plus per-ship overrides for Tier VIII–XI iconic/gimmick ships.
   - Explicitly declares:
     - `primary_role` (e.g., `ap_specialist_cl`, `radar_cl`, `he_kiter_ca`, `heavy_tank_ca`, `torpboat_dd`, `gunboat_dd`, `hybrid_dd`, `secondary_brawler_bb`, `sniper_bb`, `battlecruiser_bb`, `strike_cv`, `submarine`)
     - `fixed_capabilities` (e.g., `["ap_only", "superheal", "torpedoes", "strong_aa"]`)
     - `optional_slots` (e.g., `{"utility_slot": ["smoke", "radar"]}`)
     - `anti_capabilities` (e.g., `["no_he_shells", "fragile_citadel"]`)
     - `playstyle_zh` / `playstyle_en` (1-sentence tactical summary).
3. **Layer 3 — Per-Match Loadout Overlay (from Tier B-lite Arena State)**:
   - Resolves `optional_slots` into concrete equipped consumables (`"equipped": ["radar", "superheal", "hydro"]`, `"not_equipped": ["smoke"]`).
   - **Ambiguity safety rule**: If Tier B-lite is unavailable and a slot is ambiguous (e.g., *Minotaur* smoke vs radar), the fact sheet explicitly marks `unknown_slots: ["smoke_or_radar"]` and the Grounding Gate **forbids** any advice assuming either option!

---

## 5. Deterministic Combat Analyzer & Unified Tag Engine

New backend module `src/wows_bot/services/postgame_analyzer.py` is the **single source of truth** for both canonical player tags and the LLM's `MatchFactSheet`.

### 5.1 Percentile-Scaled, Mode-Aware, Ship-Gated Tags

Replace hardcoded raw thresholds (`1.5M`, `250k`) with **per-ship/tier percentiles** from the existing `get_ship_population_baselines()` (falling back to class×tier baselines), and disable team-collapse tags in Brawl, Operations, and Clan Battles (`game_mode` / `team_build_type_id` check).

| Tag ID | Data Requirement | Trigger Rule | Ship / Mode Guard |
| :--- | :--- | :--- | :--- |
| `devstruck` | **Tier B (`hp_curve_valid`) only** | Lost ≥75% max HP within ≤10s leading to death | None |
| `sustained_pressure` | **Tier B (`hp_curve_valid`) only** | Contiguous ≥2-min window with HP loss across ≥50% of 10s buckets and net loss ≥25% max HP (after subtracting abrupt drops) | Never inferred across decoder gaps; pursuit direction requires motion evidence |
| `early_heavy_damage_death` | Tier A | Died <4 min with received hits concentrated in AP/torp | Weak fallback when Tier B absent |
| `attrition_wall` | Tier A | `damage_received >= 1.45 * max_health` (`healed_hp_min >= 0.45 * max_health`) AND (survived OR lasted ≥12 min) | Requires `healed_hp_min > 0` |
| `dd_hunter` | Tier A (`interactions`) | Dealt ≥12k (or ≥60% target HP) to enemy DDs and/or killed ≥1 DD | Boosted weight for Radar CLs / Gunboat DDs |
| `focus_fire_magnet` | Tier A | `agro_art` ≥ 90th percentile for ship/tier OR #1 team potential | Scaled by ship/tier baseline |
| `torp_dancer` | Tier A | `agro_tpd` ≥ 85th percentile for class/tier AND `received_hits_tpd == 0` | Scaled by class/tier baseline |
| `broadside_punisher` | Tier A | High AP share + ≥3 citadels | Only for AP-capable ships |
| `early_collapse_victim` | **Tier A (`team_alive_curve`)** | Died when team was already down ≥4 ships | Random/Ranked PvP only; suppresses `sacrifice` tag |
| `late_game_clutch` | Tier B (`damage_buckets_valid`) | ≥45% damage or ≥2 kills in final third of battle | Requires Tier B |
| `role_fulfillment` | Tier A + `ShipProfile` | Hit primary role benchmarks (e.g., torpboat DD spotting+cap+torp; brawler BB secondary+tanking) | Strictly driven by `ShipProfile.primary_role` |

> **Tag parity**: Canonical tags are computed server-side and returned in the match payload (`canonical_tags`) so `PostGameSpotlight.tsx` pills and the LLM narrative always match 100%.

### 5.2 Evidence-Indexed `MatchFactSheet` Schema

Every factual claim in the fact sheet is assigned a stable **Evidence ID** (`E1`, `E2`, ...) using structured values/enums only (zero free-text prose, zero raw player nicknames, server-allowlisted map names from `map_type_id`):

```json
{
  "schema_version": 2,
  "data_tier": "replay_timeline",
  "lang": "zh",
  "match": {
    "mode": "pvp",
    "map_key": "sleeping_giant",
    "map_label": "沉睡的巨人",
    "outcome": "loss",
    "finish_reason": "SCORE",
    "duration_sec": 912,
    "team_alive_at_5m": {"friendly": 8, "enemy": 12},
    "team_collapse_before_death": true
  },
  "subject": {
    "role": "self",
    "rating_0_10": 7.8,
    "predicted_rating": 6.1,
    "impact_pr": 2180,
    "classic_pr": 1620,
    "base_xp": 1840,
    "base_xp_team_rank": 1,
    "survived": false,
    "life_time_sec": 640
  },
  "ship_profile": {
    "name": "米诺陶",
    "tier": 10,
    "class": "Cruiser",
    "nation": "uk",
    "primary_role": "ap_specialist_cl",
    "equipped_capabilities": ["ap_only", "radar", "superheal", "torpedoes", "strong_aa"],
    "anti_capabilities": ["no_he_shells", "no_smoke_equipped", "fragile_citadel"],
    "unknown_slots": []
  },
  "evidence": [
    {"id": "E1", "kind": "offense_total", "damage": 112400, "frags": 2, "accuracy_pct": 34.2, "weapons": {"ap": 89200, "torpedo": 23200}},
    {"id": "E2", "kind": "victim", "ship": "岛风", "class": "Destroyer", "damage": 18900, "killed": true, "kill_t_sec": 225, "weapons": ["ap"]},
    {"id": "E3", "kind": "victim", "ship": "得梅因", "class": "Cruiser", "damage": 41200, "citadels": 6, "killed": true, "kill_t_sec": 490, "weapons": ["ap"]},
    {"id": "E4", "kind": "tanking_heal", "max_hp": 43300, "damage_received": 68400, "healed_hp_min": 25100},
    {"id": "E4b", "kind": "sustained_hp_loss", "start_ms": 240000, "end_ms": 540000, "start_hp": 43300, "end_hp": 14200, "gross_hp_lost": 54200, "healed_hp": 25100, "net_hp_lost": 29100, "duration_sec": 300},
    {"id": "E5", "kind": "potential_window", "source": "artillery", "start_sec": 240, "end_sec": 420, "amount": 780000, "total_potential": 1420000},
    {"id": "E6", "kind": "death_burst", "killer_ship": "大和", "killer_weapon": "AP_SHELL", "at_sec": 640, "burst_window_sec": 6, "hp_lost_pct": 64.2},
    {"id": "E7", "kind": "utility", "spotting": 31200, "cap_pts": 60, "def_pts": 40, "planes": 14}
  ],
  "verified_tags": ["svp", "xp_ace", "dd_hunter", "citadel_king", "attrition_wall", "early_collapse_victim"]
}
```

- **`data_tier` enum**: `"replay_timeline"` | `"replay_results"` | `"wg_api_exact"` | `"wg_api_diluted"`.
  - When `data_tier == "wg_api_diluted"`, LLM generation is **blocked** (multi-battle merged stats are rendered via deterministic hedged copy only).
- Timeline evidence includes `sustained_hp_loss` (`start_ms`, `end_ms`, `start_hp`, `end_hp`, `gross_hp_lost`, `healed_hp`, `net_hp_lost`, `duration_sec`), `dot_pressure` (`kind`: `fire` | `flood` | `fire_and_flood`, `start_ms`, `end_ms`, `duration_sec`, `hp_lost`, `dcp_used`), `sudden_hp_drop` (window, HP lost, optional verified cause: `citadel` | `torpedo` | `sub_homing_torp` | `dutch_airstrike` | `asw_airstrike` | `cv_airstrike`), `sonar_ping_pressure` (if verified), and `pursuit_direction` only if the motion signal is available. The deterministic summary uses the same facts. For windows with sudden drops, distinguish total net HP change from the sustained portion in the narrative.
- **Privacy & Hidden Profiles**:
  - Interaction tables and AI reviews are restricted to `self` and the verified-owner team (matching `_owner_replay_team_ids`).
  - `predicted_rating` / PR are **never** placed in a fact sheet for hidden-profile players.

---

## 6. Local LLM Integration (`Qwen 3.8 Flash` via LiteLLM)

### 6.1 Deployed Endpoint & Dedicated Key (Already Provisioned)

The project uses the existing LiteLLM proxy on `oracle-arm` (the same host running `wows-discord-bot`) backed by Strata `v0.2.24` (`PURE_FP16`, 256K FP16 KV) on `lab-4090`:

- **Base URL:** `https://llm.edwardcheng.net/v1`
- **Model:** `qwen3.8-flash-next` (`$0.00` local inference; zero cloud fallback)
- **Dedicated Scoped Key (`wows-stats-police`):**
  - Stored locally (`chmod 600`) at `/home/edward/Documents/node-setup/secrets/services/litellm/wows-stats-police.key`
  - Scoped strictly to `models: ["qwen3.8-flash-next"]`, `allowed_routes: ["/v1/chat/completions", "/v1/models", "/chat/completions", "/models"]`, `max_budget: 0.01` tripwire
  - Verified isolation: `GET /v1/models` returns `['qwen3.8-flash-next']` only; `deepseek-v4.1-flash` and `qwen3.8-flash-next-uncensored` return `HTTP 403`.
  - Verified 36-case live benchmark (`6` realistic `MatchFactSheet` scenarios × `zh`/`en` × `none`/`low`/`default`, concurrency=2 on `lab-4090`):
    - **`reasoning_effort="none"`** (`avg_reas=0`, `avg_out=311`): **12/12** schema/grounding pass (`zh 6/6`, `en 6/6`), `p50=14.09s` @ 2× concurrency (**~5–7s solo**). Fastest by >2×, but had minor semantic slips on nuanced terms (e.g., labeling Halland's 28 `planes_killed` as `"空袭"` instead of `"防空"`).
    - **`reasoning_effort="low"`** (`avg_reas=668`, `avg_out=265`): **11/12** pass (`zh 5/6`, `en 6/6`, 1 `anti_cap_smoke` miss), `p50=29.30s` @ 2× concurrency (**~14–15s solo**). **Not recommended**: on Strata/LiteLLM, `low` still consumes ~668 reasoning tokens (nearly identical to `default`'s 705), paying ~90% of `default`'s latency without its accuracy edge.
    - **`default` (omitted `reasoning_effort`)** (`avg_reas=705`, `avg_out=324`): **12/12** pass (`zh 6/6`, `en 6/6`), `p50=33.39s` @ 2× concurrency (**~15–17s solo**). **Best semantic & tactical fidelity** across both `zh` and `en` (accurate WoWS terminology, zero WG-API weapon hallucinations).
- **Operational constraints**:
  - `ttl: 3600` on `lab-4090` means **never run keepalive pings** (`LLM_KEEPALIVE_INTERVAL_SECONDS=0`).
  - Cold-start load after 1h idle takes **~50–70s** (measured `68.09s`).
  - Use **`LLM_MAX_CONCURRENCY=1`** against the single RTX 4090 so each request gets full decode bandwidth (~5–7s for `none`, ~15–17s for `default` instead of halving speed across 2 concurrent calls).
  - **Recommended mode strategy**: Use **`LLM_REASONING_EFFORT=default`** for background async `self` summaries (highest tactical accuracy; UI renders deterministic summary instantly so ~15s background delivery is non-blocking), or switch to **`LLM_REASONING_EFFORT=none`** via `.env` if prioritizing ~5–7s response speed (with `LLM_MAX_TOKENS=1200` to cover ~705 reasoning + ~325 output tokens cleanly).
  - Staging (`wows-discord-bot-staging`) runs with `LLM_SUMMARY_ENABLED=false` so staging never competes with prod or generates duplicate summaries for prod matches.

### 6.2 Configuration (`src/wows_bot/config.py` & `.env.example`)

```env
# Post-Game LLM Summary (LiteLLM -> lab-4090 Qwen 3.8 Flash)
LLM_SUMMARY_ENABLED=false
LLM_BASE_URL=https://llm.edwardcheng.net/v1
LLM_API_KEY=
LLM_MODEL=qwen3.8-flash-next
LLM_TIMEOUT_SECONDS=90.0
LLM_JOB_MAX_AGE_SECONDS=300
LLM_JOB_DEADLINE_SECONDS=600   # wall-clock budget of one queued review (wows_ai_summary)
LLM_MAX_CONCURRENCY=1
LLM_TEMPERATURE=0.35
LLM_REASONING_EFFORT=default
LLM_MAX_TOKENS=1200
LLM_AUTO_GENERATE_SELF=true
LLM_DISCORD_BLURB_ENABLED=false
```

- Reuse a single shared `httpx.AsyncClient` with strict response-size cap (64 KiB) and one wall-clock deadline across admission, call, and any retry.
- Distinguish failure classes: `429` / rate-limit, upstream `502/503` (GPU/lab-4090 offline → open circuit breaker for 60s), `finish_reason == "length"` (truncated JSON), refusal, and grounding-gate rejection.

### 6.3 Language-Specific Prompts, Fast/Concise Output & Evidence-Ref Grounding Gate

#### Dedicated Language-Specific Prompt Templates (`zh` vs `en`)
Instead of a single English system prompt with a `"reply in Chinese"` suffix, `src/wows_bot/services/llm_prompts.py` maintains **two native prompt modules (`PROMPT_ZH`, `PROMPT_EN`)**:
- **Full localized context**: Every extracted fact in `MatchFactSheet` (offense, victims, `sustained_hp_loss`, `dot_pressure` fire/flood, `sudden_hp_drop`, `sub_homing_torp`, `dutch_airstrike` / `asw_airstrike` / `cv_airstrike`, `potential_window`, `healed_hp_min`, `ShipProfile` capabilities/anti-capabilities, and `verified_tags`) is serialized into the target language **before** calling the LLM (using native WoWS terminology: e.g., `核心区`, `大保健`, `损管`, `荷巡空袭`, `潜艇声呐雷`, `持续起火/进水`, `扛压` in `zh`; `citadel`, `Repair Party`, `DCP`, `Dutch airstrike`, `sub homing torps`, `perma-fire/flood`, `tanking` in `en`).
- **Complete information, concise synthesis**: The prompt passes the **entire compact `MatchFactSheet`** (~600–1,000 input tokens, prefill <1s on `lab-4090`) and instructs the model to synthesize only the 2–3 highest-signal combat arcs rather than listing every number.

#### Speed & Conciseness Budget
- **Empirical choice (`default` vs `none`, skipping `low`)**: The 36-case `zh`/`en` benchmark showed `low` hits the same ~705 reasoning-token ceiling as `default` (`p50 29.3s` vs `33.4s` @ 2× concurrency). With `LLM_MAX_CONCURRENCY=1`:
  - **`default` (recommended for async background `self` reviews)**: **12/12** pass + highest semantic fidelity in both `zh` and `en` (~15–17s solo warm; non-blocking via WebSocket push).
  - **`none` (fast mode / optional on-demand clicks)**: **12/12** schema pass at **~5–7s solo warm** (>2× faster), configurable via `.env` (`LLM_REASONING_EFFORT=none`).
- **Tight output schema caps** (target ~200–320 output tokens):
  - `headline`: ≤24 zh chars / ≤55 en chars
  - `summary`: 1–2 punchy sentences (≤110 zh chars / ≤200 en chars)
  - `claims`: 2–3 short bullets (≤50 zh chars / ≤95 en chars each) citing `fact_refs`
  - `role_fit`: `verdict` enum + 1 short phrase (≤45 zh chars / ≤85 en chars)
  - `coaching_tip`: 1 concrete, ship-accurate sentence (≤60 zh chars / ≤110 en chars)

To eliminate hallucinations (such as attributing match-total healing to a specific 3-minute window, inventing kill timestamps, or giving smoke advice to a Radar Minotaur), the LLM returns **evidence-linked structured JSON**:

```json
{
  "headline": "雷达米诺陶绝境反杀双船，虽败犹荣的SVP",
  "summary": "驾驶未带烟的雷达纯AP轻巡米诺陶，你在队内早期崩盘的逆风下仍斩获裸经验第一与SVP。",
  "claims": [
    {"text": "第3分45秒用AP击沉敌方岛风（1.89万伤），第8分10秒6核心击沉得梅因（4.12万伤）", "fact_refs": ["E2", "E3"]},
    {"text": "全局限伤承压并至少回血2.51万，04:00–07:00期间顶住78万炮击潜在伤害", "fact_refs": ["E4", "E5"]},
    {"text": "第10分40秒遭大和AP在6秒内打出64%血量爆发击沉", "fact_refs": ["E6"]}
  ],
  "role_fit": {
    "verdict": "exemplary",
    "note": "充分发挥了雷达纯AP轻巡抓驱逐、打侧身核心与大保健续航的定位。"
  },
  "coaching_tip": "未带烟雾时面对大和460mm碾压主炮，中后期推进前需预留岛屿掩体与撤退角度。",
  "tone": "positive"
}
```

#### Deterministic Grounding Gate (`src/wows_bot/services/llm_summary.py`)
Every response must pass **all 6 checks** before caching or display:
1. **Schema & Bounds**: Strict JSON Schema validation (`maxLength` enforced; `LLM_MAX_TOKENS=1200` leaves ample headroom for `default` ~705 reasoning tokens + ~325 concise JSON output tokens without truncation).
2. **Evidence Reference Check**: Every `claim.fact_refs` ID must exist in `MatchFactSheet.evidence`; non-empty `claims[]` (1–3 items).
3. **Numeric Grounding Check**: Extract all numeric quantities from `headline`, `summary`, `claims`, and `coaching_tip` (normalizing `2.51万` / `25.1k` / `25,100` / `64%` / `04:00–07:00`), and verify every number matches a referenced fact within rounding tolerance.
4. **Time Window and Attribution Check**: Ground each timestamp, duration, and HP pair in the same referenced event or segment. Require its verified cause for a torpedo or citadel claim and a referenced `pursuit_direction` fact for a pursuit claim. HP and damage buckets alone support descriptions such as “under sustained pressure.”
5. **Capability & Anti-Capability Lexicon (Negation-Aware)**:
   - Per-language (`zh` / `en`) lexicons for HE/fire (`点火|起火|燃烧`), smoke (`拉烟|烟雾`), torpedoes (`鱼雷|雷击`), radar (`雷达`), and citadels (`核心`).
   - Reject affirmative mentions of any item in `anti_capabilities` or `unknown_slots` (while allowing explicit negations like `"未带烟"` / `"无法点火"` / `"no smoke equipped"`).
6. **Sanitization & Tone Consistency**:
   - Strip HTML/Markdown control tags, zero-width/bidi characters, and reject leaked placeholders (`PLAYER_SELF`).
   - Verify `tone` agrees with `rating_0_10` and `verified_tags`.

On validation failure or provider error, the system immediately serves **Ship-Aware Deterministic Summary v2** and records a short cooldown (`60s`) so a transient failure never permanently poisons the cache.

---

## 7. Multi-Replica Persistence, Queuing, API & UX

### 7.1 Additive SQLite Schema Migration (`SCHEMA_VERSION = 11`)

All migrations are **strictly additive** (new tables + nullable columns) so prod (`v10`) and staging (`v11`) safely share the SQLite WAL database during rolling deployments:

1. **`ship_profiles`**:
   - `ship_id INTEGER PRIMARY KEY`, `primary_role TEXT`, `capabilities_json TEXT`, `anti_capabilities_json TEXT`, `stats_snapshot_json TEXT`, `playstyle_zh TEXT`, `playstyle_en TEXT`, `source_version INTEGER`, `updated_at INTEGER`
2. **`radar_replay_timelines`**:
   - `roster_key TEXT NOT NULL`, `arena_unique_id INTEGER NOT NULL`, `uploader_account_db_id INTEGER NOT NULL`, `owner_account_id TEXT NOT NULL`, `timeline_json TEXT NOT NULL`, `signal_flags_json TEXT NOT NULL`, `created_at INTEGER NOT NULL`, `updated_at INTEGER NOT NULL`
   - `PRIMARY KEY (roster_key, arena_unique_id, uploader_account_db_id, owner_account_id)`
   - Pruned alongside `radar_replay_results` and on account deletion (`accounts_repo.py`).
3. **`match_ai_summaries` (Battle-Scoped Deduplication — One Generation per Player, Shared Across Squad & Clients)**:
   - Keyed by canonical **`battle_key`** rather than per-owner `live_matches.id`, so all squadmates in a division and all clients/sessions of the same user share **one** LLM generation and see the **exact same summary** for any player in that battle:
     - Replay-backed: `battle_key = "arena:{realm}:{roster_key}:{arena_unique_id}"`
     - Pre-replay (WG API): `battle_key = "corr:{realm}:{correlation_key}"`
   - Columns:
     - `deployment_scope TEXT NOT NULL` (always `'prod'` since schema v16: reviews are shared by prod and the staging replica, independent of `WG_AUTH_ORIGIN`)
     - `battle_key TEXT NOT NULL`
     - `subject_account_db_id INTEGER NOT NULL` (the WoWS player being summarized — 1 generation per player per battle, never per client!)
     - `lang TEXT NOT NULL`
     - `input_revision TEXT NOT NULL` (canonical digest of fact sheet inputs, excluding volatile rating-model tuning so updates regenerate lazily on view)
     - `model_id TEXT NOT NULL`
     - `prompt_version TEXT NOT NULL`
     - `schema_version INTEGER NOT NULL`
     - `status TEXT NOT NULL` (`'pending'` | `'ready'` | `'failed_cooldown'`)
     - `lease_token TEXT`
     - `lease_expires_at INTEGER`
     - `generator_kind TEXT` (`'llm'` | `'deterministic_v2'`)
     - `summary_json TEXT`
     - `created_at INTEGER NOT NULL`, `updated_at INTEGER NOT NULL`
     - `PRIMARY KEY (deployment_scope, battle_key, subject_account_db_id, lang, input_revision, model_id, prompt_version, schema_version)`
   - **Retention**: `accounts_repo.py` prunes `match_ai_summaries` rows whose `battle_key` is no longer referenced by any `live_matches` row (or past the match retention TTL), and scrubs owner-only rows on account deletion.

### 7.2 Cross-Replica Job Queue, Request Coalescing & Race-Free Publishing

- Dedicated Honker queue: **`wows_ai_summary`** (never mixed with `wows_postgame`, which acks unrecognized job types!).
- **Battle-scoped request deduplication & atomic claim-and-publish flow**:
  1. Resolve `battle_key` from the match (`arena:...` when replay-attached, else `corr:...`). Enqueue a job when a match finalizes, upgrades to Tier A replay, or receives a Tier B timeline (persisting a monotonic `telemetry_revision` so telemetry-only upgrades trigger regeneration).
  2. **In-flight coalescing across squadmates & multiple clients**: Worker claims `(deployment_scope, battle_key, subject_account_db_id, lang, input_revision, model_id, prompt_version, schema_version)` atomically via `INSERT OR IGNORE ... status='pending', lease_token=...`. If another squadmate or second client already claimed or completed that exact key, **no duplicate LLM call is made** — the caller immediately gets the cached `'ready'` row or attaches to the existing `'pending'` revision!
  3. Worker **closes the SQLite write transaction**, then calls LiteLLM over HTTP.
  4. Before writing `'ready'`, worker opens a short compare-and-set transaction verifying both `lease_token` matches AND the battle's `telemetry_revision` has not advanced (preventing a slow WG-API job from ever overwriting a newer Replay-backed summary!).
- **Squad Fan-Out WebSocket + Polling Recovery**:
  - When a `(battle_key, subject_account_db_id, lang)` summary transitions to `'ready'`, the server fans out `radar.summary_ready` (`{match_id, account_db_id, lang, input_revision, status}`) to **every authorized owner** whose `live_matches` row maps to that `battle_key` (using each owner's own `match_id` so every squadmate's UI updates identically!).
  - Desktop ignores stale revisions and falls back to bounded `GET /api/v1/radar/matches/{match_id}/players/{account_db_id}/summary` polling while `status == "pending"` (recovering cleanly from dropped WS frames or cross-replica execution).

### 7.3 API Endpoints (all under `/api/v1/radar/...`)

- `POST /api/v1/radar/matches/{match_id}/replay-results` — Tier A battle-results upload (existing 4 MiB cap; untouched by Tier B).
- `POST /api/v1/radar/matches/{match_id}/replay-timeline` — Separate Tier B-lite + Tier B timeline upload (128 KiB cap, server-side verified against Tier A).
- `GET /api/v1/radar/matches/{match_id}/players/{account_db_id}/summary?lang=zh` — Fetch cached AI summary + deterministic fallback + `status` (`ready` / `pending` / `unavailable`).
- `POST /api/v1/radar/matches/{match_id}/players/{account_db_id}/summary` — On-demand trigger for `self` or verified-owner teammates (rate-limited per owner + global budget; returns `200` if cached or `202 Accepted` with deterministic fallback + pending revision).

### 7.4 Desktop UI & Discord Card Integration

- **[PostGameSpotlight.tsx](../desktop/src/components/PostGameSpotlight.tsx)**:
  - Displays `headline`, `summary`, `claims[]` pills, `role_fit` badge, collapsible `coaching_tip`, and source badge (`Qwen 3.8 Flash` vs `Ship-Aware Engine`).
  - Displays Tier A combat telemetry chips: Potential source split (Art/Torp/Air), Received damage split & `healed_hp_min` (`≥25.1k`), `Killed by <Ship> (<Weapon>)`, and Top Victims.
- **[PlayerBreakdownDrawer.tsx](../desktop/src/components/PlayerBreakdownDrawer.tsx)**:
  - Adds **"Combat Breakdown & Timeline"** panel with per-target damage, attacker breakdown when available, and a compact HP timeline showing sustained-loss spans, sudden-drop and heal markers, and visible breaks for decoder gaps. Marker details show timestamp, HP change, and cause when verified. Display potential pacing when available and offer **"AI Review"** to owner-team players.
- **Discord Post-Game Cards** (Phase 5, opt-in per user & gated by `LLM_DISCORD_BLURB_ENABLED`):
  - Requires an explicit, authorized mapping from `match_group_id` → owner-scoped `match_ai_summaries` row.
  - Reuses already-cached `headline` only (never delays Discord delivery waiting on a cold LLM load); strips zero-width/bidi characters and keeps `allowed_mentions` disabled.

---

## 8. Phased Implementation Roadmap & Verification Gates

| Phase | Scope | Key Files | Verification & Exit Gates |
| :--- | :--- | :--- | :--- |
| **Phase 0: Evidence & Spike** | Collect 3 real replays (2 squadmates + 1 Co-op/bots), commit trimmed fixtures, verify `interactions` coverage/key space & dedupe, prototype `wows-toolkit` Tier B spike on 1 build, probe `json_schema` on `qwen3.8-flash-next`. | `tests/fixtures/`, spike script | Fixture-verified `interactions` schema; Tier B binary size/RAM/p95 latency report; live `qwen3.8-flash-next` probe passing. |
| **Phase 1: Tier A Deep Extraction** | Versioned `wows-constants` cache (`v2/`), strict validators + local enums, frozen v4 fingerprint, perspective-scoped merge + `V5_PLAYER_BACKFILL_FIELDS`, `vehicle_id` join, `potential_breakdown`, `received_damage_breakdown`, `healed_hp_min`, `interactions_dealt`, Tier A `kill_feed` + `team_alive_curve`. | `replay_results.py`, `radar.py`, `13533378.json`, `tests/` | v1–v4 ↔ v5 bidirectional merge tests; sparse→complete v5 test; squadmate 0-conflict test; interaction sum invariant tests. |
| **Phase 2: Ship Profiles & Unified Tags** | Additive Schema v11 (`ship_profiles`), WG `default_profile` sync, curated `ship_archetypes_overrides.json`, percentile-scaled server-side `postgame_analyzer.py` + canonical tags + Ship-Aware Deterministic Summary v2. | `schema.py`, `wg_api.py`, `ship_profiles.py`, `ship_archetypes_overrides.json`, `postgame_analyzer.py`, `postgameTags.ts` | Iconic ship suite (*Minotaur*, *Halland*, *Schlieffen*, *Shimakaze*, *Napoli*, *Worcester*) verifies zero impossible tags/advice; TS/Python tag parity. |
| **Phase 3: Replay HP Timeline & Deterministic Summary** | `replay_timeline.rs` for compact HP, bursts, heals, and arena loadout. Separate timeline upload, server-side cross-check, persistence, and Drawer timeline. Add damage/potential buckets when cadence checks pass. | `replay_timeline.rs`, `replay_scan.rs`, `replayAttach.ts`, `app.py`, `routes_radar.py`, `postgame_analyzer.py` | A five-minute 70k→10k trace and a one-hit 70k→10k trace yield distinct facts. Compaction preserves annotated hit/heal/death events, mixed segments avoid double-counting, gaps break spans, and unverified weapon/pursuit claims stay absent. Verify the upload caps, forged-signal rejection, and fallback on unsupported builds. |
| **Phase 4: Local Qwen 3.8 Flash Pipeline & UI** | Additive Schema v11 (`match_ai_summaries` keyed by canonical `battle_key` + `subject_account_db_id`), leased Honker jobs with cross-squad/cross-client coalescing, evidence grounding, summary endpoints, squad fan-out WS invalidation + poll fallback, and Spotlight/Drawer AI review. Use the same verified HP facts as the deterministic summary. | `config.py`, `llm_summary.py`, `routes_radar.py`, `worker.py`, `PostGameSpotlight.tsx`, `PlayerBreakdownDrawer.tsx` | Grounding checks reject unsupported cause, pursuit, and time-window claims. Verify 3 concurrent squadmates / 2 clients trigger only **1** LLM call per `(battle_key, subject, lang)` and receive identical results; verify stale-job races, hidden profiles, diluted mode, cold-start fallback, and retention. |
| **Phase 5: Discord Blurb & Eval Harness** | Opt-in cached headline on Discord cards (explicit `match_group_id` auth mapping) + 20+ golden-match evaluation harness scoring factual accuracy & role fit on `qwen3.8-flash-next`. | `worker.py`, `renderer.py`, `scripts/eval_postgame_summaries.py` | Zero Discord latency regression; 100% grounding pass rate on golden fixture suite. |
