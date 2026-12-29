"""SQLite WAL initialization, Honker database wrapper, and versioned schema migrations."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import honker
from loguru import logger

# Policy: migrations must be additive/backward-compatible because prod and staging
# share one DB; older code must keep running on a newer schema.
SCHEMA_VERSION = 18

MIGRATION_V1_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS guild_settings (
        guild_id TEXT PRIMARY KEY,
        default_lang TEXT NOT NULL DEFAULT 'zh',
        auto_post_channel_id TEXT,
        auto_group_divisions INTEGER NOT NULL DEFAULT 1,
        command_prefix TEXT NOT NULL DEFAULT 'wws',
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_bindings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        gamevox_user_id TEXT NOT NULL,
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL,
        is_default INTEGER NOT NULL DEFAULT 1,
        lang_override TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(gamevox_user_id, realm, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_user_bindings_user ON user_bindings(gamevox_user_id, is_default DESC)",
    """
    CREATE TABLE IF NOT EXISTS tracked_accounts (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL DEFAULT '',
        clan_id INTEGER,
        clan_tag TEXT,
        last_battle_time INTEGER NOT NULL DEFAULT 0,
        last_polled_at INTEGER NOT NULL DEFAULT 0,
        baseline_seeded INTEGER NOT NULL DEFAULT 0,
        hidden_profile INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (realm, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tracked_accounts_realm ON tracked_accounts(realm, last_polled_at)",
    """
    CREATE TABLE IF NOT EXISTS tracked_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        guild_id TEXT NOT NULL,
        channel_id TEXT NOT NULL,
        subscribed_by_user_id TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL,
        UNIQUE(realm, account_id, channel_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tracked_subs_lookup ON tracked_subscriptions(realm, account_id, enabled)",
    "CREATE INDEX IF NOT EXISTS idx_tracked_subs_guild ON tracked_subscriptions(guild_id, enabled)",
    """
    CREATE TABLE IF NOT EXISTS ship_snapshots (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        ship_id INTEGER NOT NULL,
        stats_json TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (realm, account_id, ship_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_snapshots (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        snapshot_date TEXT NOT NULL,
        summary_json TEXT NOT NULL,
        ships_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        PRIMARY KEY (realm, account_id, snapshot_date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS match_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        realm TEXT NOT NULL,
        battle_type TEXT NOT NULL,
        battle_time INTEGER NOT NULL,
        is_win INTEGER NOT NULL,
        expected_div_size INTEGER NOT NULL DEFAULT 1,
        min_tier INTEGER NOT NULL DEFAULT 0,
        max_tier INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'collecting',
        created_at INTEGER NOT NULL,
        finalized_at INTEGER,
        image_path TEXT
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_match_groups_collecting
    ON match_groups(status, realm, battle_type, is_win, battle_time)
    """,
    """
    CREATE TABLE IF NOT EXISTS battle_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_group_id INTEGER NOT NULL,
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL,
        clan_tag TEXT,
        ship_id INTEGER NOT NULL,
        ship_tier INTEGER NOT NULL DEFAULT 0,
        battle_type TEXT NOT NULL,
        battle_time INTEGER NOT NULL,
        battles_delta INTEGER NOT NULL DEFAULT 1,
        wins_delta INTEGER NOT NULL DEFAULT 0,
        survived_delta INTEGER NOT NULL DEFAULT 0,
        damage_delta INTEGER NOT NULL DEFAULT 0,
        frags_delta INTEGER NOT NULL DEFAULT 0,
        xp_delta INTEGER NOT NULL DEFAULT 0,
        spotting_delta INTEGER NOT NULL DEFAULT 0,
        potential_delta INTEGER NOT NULL DEFAULT 0,
        planes_delta INTEGER NOT NULL DEFAULT 0,
        main_hits_delta INTEGER NOT NULL DEFAULT 0,
        main_shots_delta INTEGER NOT NULL DEFAULT 0,
        pr_value REAL NOT NULL DEFAULT 0.0,
        created_at INTEGER NOT NULL,
        FOREIGN KEY (match_group_id) REFERENCES match_groups(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_battle_records_group ON battle_records(match_group_id)",
    "CREATE INDEX IF NOT EXISTS idx_battle_records_account ON battle_records(realm, account_id, battle_time DESC)",
    """
    CREATE TABLE IF NOT EXISTS match_deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_group_id INTEGER NOT NULL,
        channel_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        message_id TEXT,
        error TEXT,
        delivered_at INTEGER,
        UNIQUE(match_group_id, channel_id),
        FOREIGN KEY (match_group_id) REFERENCES match_groups(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS encyclopedia_ships (
        ship_id INTEGER PRIMARY KEY,
        name_en TEXT NOT NULL,
        name_zh TEXT NOT NULL,
        tier INTEGER NOT NULL DEFAULT 0,
        ship_type TEXT NOT NULL DEFAULT '',
        nation TEXT NOT NULL DEFAULT '',
        is_premium INTEGER NOT NULL DEFAULT 0,
        is_special INTEGER NOT NULL DEFAULT 0,
        icon_small TEXT NOT NULL DEFAULT '',
        icon_medium TEXT NOT NULL DEFAULT '',
        icon_large TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pr_expected_values (
        ship_id INTEGER PRIMARY KEY,
        average_damage REAL NOT NULL,
        average_frags REAL NOT NULL,
        win_rate REAL NOT NULL,
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at INTEGER NOT NULL
    )
    """,
)

MIGRATION_V2_SQL: tuple[str, ...] = (
    # Dedicated user language preferences table (works even for unbound users)
    """
    CREATE TABLE IF NOT EXISTS user_preferences (
        gamevox_user_id TEXT PRIMARY KEY,
        lang TEXT NOT NULL DEFAULT 'zh',
        updated_at INTEGER NOT NULL
    )
    """,
    # Lease timestamp on match_deliveries so crashed 'sending' slots can be reclaimed
    "ALTER TABLE match_deliveries ADD COLUMN claimed_at INTEGER",
)

MIGRATION_V3_SQL: tuple[str, ...] = (
    # Pivot from GameVox to native Discord user IDs (preserves existing constraints & indexes)
    "ALTER TABLE user_bindings RENAME COLUMN gamevox_user_id TO discord_user_id",
    "ALTER TABLE user_preferences RENAME COLUMN gamevox_user_id TO discord_user_id",
)

MIGRATION_V4_SQL: tuple[str, ...] = (
    # Unified desktop/API accounts (fail-closed is_approved=0; links to Discord bot data via discord_user_id)
    """
    CREATE TABLE IF NOT EXISTS app_accounts (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE,
        email_verified INTEGER NOT NULL DEFAULT 0,
        password_hash TEXT,
        display_name TEXT NOT NULL DEFAULT '',
        avatar_url TEXT NOT NULL DEFAULT '',
        discord_user_id TEXT UNIQUE,
        discord_username TEXT NOT NULL DEFAULT '',
        token_version INTEGER NOT NULL DEFAULT 1,
        is_approved INTEGER NOT NULL DEFAULT 0,
        is_admin INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        last_login_at INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_app_accounts_discord ON app_accounts(discord_user_id)",
    """
    CREATE TABLE IF NOT EXISTS email_action_tokens (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        purpose TEXT NOT NULL,
        token_hash TEXT UNIQUE NOT NULL,
        expires_at INTEGER NOT NULL,
        used_at INTEGER,
        created_at INTEGER NOT NULL,
        FOREIGN KEY (account_id) REFERENCES app_accounts(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_email_tokens_account ON email_action_tokens(account_id, purpose)",
    """
    CREATE TABLE IF NOT EXISTS invite_codes (
        code TEXT PRIMARY KEY,
        created_by_admin_id TEXT NOT NULL DEFAULT '',
        max_uses INTEGER NOT NULL DEFAULT 1,
        uses_count INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER,
        revoked_at INTEGER,
        created_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_sessions (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        family_id TEXT NOT NULL,
        refresh_token_hash TEXT UNIQUE NOT NULL,
        replaced_by TEXT,
        device_name TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        revoked_at INTEGER,
        last_used_at INTEGER NOT NULL,
        FOREIGN KEY (account_id) REFERENCES app_accounts(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_app_sessions_account ON app_sessions(account_id, revoked_at)",
    "CREATE INDEX IF NOT EXISTS idx_app_sessions_family ON app_sessions(family_id)",
    """
    CREATE TABLE IF NOT EXISTS app_follows (
        app_account_id TEXT NOT NULL,
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        PRIMARY KEY (app_account_id, realm, account_id),
        FOREIGN KEY (app_account_id) REFERENCES app_accounts(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS account_audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id TEXT NOT NULL,
        action TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_audit_account ON account_audit_log(account_id, created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS player_name_cache (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL,
        nickname_lower TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (realm, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_player_name_cache_lookup ON player_name_cache(realm, nickname_lower)",
    """
    CREATE TABLE IF NOT EXISTS ship_population_baselines (
        ship_id INTEGER PRIMARY KEY,
        sample_players INTEGER NOT NULL DEFAULT 0,
        total_battles INTEGER NOT NULL DEFAULT 0,
        avg_spotting REAL NOT NULL DEFAULT 0.0,
        avg_potential REAL NOT NULL DEFAULT 0.0,
        avg_planes REAL NOT NULL DEFAULT 0.0,
        avg_survival REAL NOT NULL DEFAULT 0.0,
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS live_matches (
        id TEXT PRIMARY KEY,
        owner_account_id TEXT NOT NULL,
        ingest_idempotency_key TEXT NOT NULL,
        correlation_key TEXT NOT NULL,
        realm TEXT NOT NULL,
        map_name TEXT NOT NULL DEFAULT '',
        map_display_name TEXT NOT NULL DEFAULT '',
        match_group TEXT NOT NULL DEFAULT 'pvp',
        game_logic TEXT NOT NULL DEFAULT '',
        started_at INTEGER NOT NULL,
        ended_at INTEGER,
        deadline_at INTEGER,
        status TEXT NOT NULL DEFAULT 'live',
        outcome TEXT NOT NULL DEFAULT 'unknown',
        rating_model_version TEXT NOT NULL DEFAULT 'v1',
        coverage_json TEXT NOT NULL DEFAULT '{}',
        summary_json TEXT NOT NULL DEFAULT '{}',
        players_json TEXT NOT NULL DEFAULT '[]',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(owner_account_id, ingest_idempotency_key),
        FOREIGN KEY (owner_account_id) REFERENCES app_accounts(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_live_matches_owner ON live_matches(owner_account_id, started_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_live_matches_corr ON live_matches(correlation_key, started_at DESC)",
)

MIGRATION_V5_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS radar_replay_results (
        roster_key TEXT PRIMARY KEY,
        realm TEXT NOT NULL,
        arena_unique_id INTEGER NOT NULL DEFAULT 0,
        game_build INTEGER NOT NULL DEFAULT 0,
        constants_build INTEGER NOT NULL DEFAULT 0,
        results_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_radar_replay_results_created ON radar_replay_results(created_at)",
)

MIGRATION_V6_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS radar_replay_results_v6 (
        roster_key TEXT NOT NULL,
        arena_unique_id INTEGER NOT NULL DEFAULT 0,
        realm TEXT NOT NULL,
        match_started_at INTEGER NOT NULL DEFAULT 0,
        game_build INTEGER NOT NULL DEFAULT 0,
        constants_build INTEGER NOT NULL DEFAULT 0,
        results_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (roster_key, arena_unique_id)
    )
    """,
    """
    INSERT OR IGNORE INTO radar_replay_results_v6 (
        roster_key, arena_unique_id, realm, match_started_at, game_build, constants_build,
        results_json, created_at, updated_at
    )
    SELECT roster_key, arena_unique_id, realm, created_at, game_build, constants_build,
           results_json, created_at, updated_at
    FROM radar_replay_results
    """,
    "DROP TABLE radar_replay_results",
    "ALTER TABLE radar_replay_results_v6 RENAME TO radar_replay_results",
    "CREATE INDEX IF NOT EXISTS idx_radar_replay_results_created ON radar_replay_results(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_radar_replay_results_roster_time ON radar_replay_results(roster_key, match_started_at)",
)

MIGRATION_V7_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS pr_baseline_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        realm_scope TEXT NOT NULL DEFAULT 'global',
        mode TEXT NOT NULL DEFAULT 'pvp',
        fetched_at INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        is_fallback INTEGER NOT NULL DEFAULT 0,
        ship_count INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pr_baseline_ships (
        snapshot_id INTEGER NOT NULL,
        ship_id INTEGER NOT NULL,
        average_damage REAL NOT NULL,
        average_frags REAL NOT NULL,
        win_rate REAL NOT NULL,
        PRIMARY KEY (snapshot_id, ship_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rating_baseline_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        model_version TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        sample_arenas INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rating_baseline_metrics (
        snapshot_id INTEGER NOT NULL,
        realm_scope TEXT NOT NULL DEFAULT 'global',
        mode TEXT NOT NULL DEFAULT 'pvp',
        cohort_key TEXT NOT NULL,
        match_top_tier INTEGER NOT NULL DEFAULT 0,
        metric TEXT NOT NULL,
        sample_battles INTEGER NOT NULL,
        distinct_arenas INTEGER NOT NULL,
        median REAL NOT NULL,
        mean REAL NOT NULL,
        iqr REAL NOT NULL DEFAULT 0.0,
        PRIMARY KEY (snapshot_id, realm_scope, mode, cohort_key, match_top_tier, metric)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS radar_player_match_scores (
        realm TEXT NOT NULL,
        roster_key TEXT NOT NULL,
        arena_unique_id INTEGER NOT NULL DEFAULT 0,
        account_id INTEGER NOT NULL,
        model_version TEXT NOT NULL,
        played_at INTEGER NOT NULL,
        ship_id INTEGER NOT NULL,
        ship_type TEXT NOT NULL DEFAULT '',
        tier INTEGER NOT NULL DEFAULT 0,
        mode TEXT NOT NULL DEFAULT 'pvp',
        signal_tier TEXT NOT NULL,
        actual_raw_xp INTEGER,
        actual_base_xp INTEGER,
        actual_impact_pr INTEGER,
        actual_classic_pr INTEGER,
        actual_rating_v2 REAL,
        lobby_median_raw_xp REAL,
        short_game INTEGER NOT NULL DEFAULT 0,
        is_afk INTEGER NOT NULL DEFAULT 0,
        snapshot_id INTEGER,
        PRIMARY KEY (realm, roster_key, arena_unique_id, account_id, model_version)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_radar_player_match_scores_acct
    ON radar_player_match_scores(realm, account_id, played_at DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_radar_player_match_scores_cohort
    ON radar_player_match_scores(mode, signal_tier, ship_id, is_afk)
    """,
    """
    INSERT INTO pr_baseline_snapshots (source, fetched_at, content_hash, ship_count, is_active)
    SELECT 'wows_numbers', agg.fetched_at, 'legacy_migrated', agg.ship_count, 1
    FROM (
        SELECT MAX(updated_at) AS fetched_at, COUNT(*) AS ship_count
        FROM pr_expected_values
    ) AS agg
    WHERE agg.ship_count > 0 AND NOT EXISTS (
        SELECT 1 FROM pr_baseline_snapshots
        WHERE source = 'wows_numbers' AND realm_scope = 'global' AND mode = 'pvp'
    )
    """,
    """
    INSERT OR IGNORE INTO pr_baseline_ships (
        snapshot_id, ship_id, average_damage, average_frags, win_rate
    )
    SELECT s.id, v.ship_id, v.average_damage, v.average_frags, v.win_rate
    FROM pr_baseline_snapshots s CROSS JOIN pr_expected_values v
    WHERE s.source = 'wows_numbers' AND s.realm_scope = 'global' AND s.mode = 'pvp'
      AND s.content_hash = 'legacy_migrated' AND s.is_active = 1
    """,
)

MIGRATION_V8_SQL: tuple[str, ...] = (
    # Permanent server-side WG OpenID authorizations (single canonical owner_key + staging/prod isolation)
    """
    CREATE TABLE IF NOT EXISTS wg_authorizations (
        id TEXT PRIMARY KEY,
        origin TEXT NOT NULL DEFAULT 'prod',
        wg_application_id_hash TEXT NOT NULL DEFAULT '',
        realm TEXT NOT NULL,
        wg_account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL DEFAULT '',
        owner_key TEXT NOT NULL,
        token_kid TEXT NOT NULL,
        token_ct TEXT NOT NULL,
        token_expires_at INTEGER NOT NULL,
        token_gen INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'active',
        last_used_at INTEGER NOT NULL DEFAULT 0,
        last_prolonged_at INTEGER NOT NULL DEFAULT 0,
        prolong_fail_count INTEGER NOT NULL DEFAULT 0,
        first_invalid_at INTEGER,
        last_transferred_at INTEGER NOT NULL DEFAULT 0,
        lease_owner TEXT NOT NULL DEFAULT '',
        lease_until INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE (realm, wg_account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_wg_auth_owner ON wg_authorizations(owner_key)",
    "CREATE INDEX IF NOT EXISTS idx_wg_auth_maint ON wg_authorizations(origin, status, token_expires_at)",
    # Encrypted private port + wallet snapshots (cached separately from public _ProjectionCache)
    """
    CREATE TABLE IF NOT EXISTS wg_private_snapshots (
        realm TEXT NOT NULL,
        wg_account_id INTEGER NOT NULL,
        authorization_id TEXT NOT NULL,
        payload_kid TEXT NOT NULL,
        payload_ct TEXT NOT NULL,
        ship_count INTEGER NOT NULL DEFAULT 0,
        fetched_at INTEGER NOT NULL,
        PRIMARY KEY (realm, wg_account_id)
    )
    """,
    # Side table for Vortex ship tags/raw names (never alters encyclopedia_ships for v7 compat)
    """
    CREATE TABLE IF NOT EXISTS encyclopedia_ship_tags (
        ship_id INTEGER PRIMARY KEY,
        vortex_group TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        raw_name TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL
    )
    """,
    # Festive/currency preferences keyed by canonical owner_key (never alters user_preferences)
    """
    CREATE TABLE IF NOT EXISTS user_festive_preferences (
        owner_key TEXT PRIMARY KEY,
        preferred_currency TEXT NOT NULL DEFAULT 'USD'
            CHECK (preferred_currency IN ('USD', 'EUR', 'CNY', 'JPY')),
        updated_at INTEGER NOT NULL
    )
    """,
)

MIGRATION_V9_SQL: tuple[str, ...] = (
    # Persistent WG public account + ship stats + clan cache for instant stale-while-revalidate responses
    """
    CREATE TABLE IF NOT EXISTS wg_account_stats_cache (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        account_info_json TEXT NOT NULL,
        ships_stats_json TEXT NOT NULL,
        clan_json TEXT,
        fetched_at INTEGER NOT NULL,
        PRIMARY KEY (realm, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_wg_account_stats_cache_fetched ON wg_account_stats_cache(fetched_at)",
)

MIGRATION_V10_SQL: tuple[str, ...] = (
    # Strictly additive origin-scoped WG OpenID tables for non-prod origins (e.g. staging/dev)
    # so prod (wg_authorizations / wg_private_snapshots) and staging/dev sharing one SQLite DB
    # with separate WG_TOKEN_KEYS keyrings can stay authorized simultaneously without overwriting
    # or showing undecryptable rows to each other.
    """
    CREATE TABLE IF NOT EXISTS wg_origin_authorizations (
        id TEXT PRIMARY KEY,
        origin TEXT NOT NULL CHECK (origin != 'prod' AND length(trim(origin)) > 0),
        wg_application_id_hash TEXT NOT NULL DEFAULT '',
        realm TEXT NOT NULL,
        wg_account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL DEFAULT '',
        owner_key TEXT NOT NULL,
        token_kid TEXT NOT NULL,
        token_ct TEXT NOT NULL,
        token_expires_at INTEGER NOT NULL,
        token_gen INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'active',
        last_used_at INTEGER NOT NULL DEFAULT 0,
        last_prolonged_at INTEGER NOT NULL DEFAULT 0,
        prolong_fail_count INTEGER NOT NULL DEFAULT 0,
        first_invalid_at INTEGER,
        last_transferred_at INTEGER NOT NULL DEFAULT 0,
        lease_owner TEXT NOT NULL DEFAULT '',
        lease_until INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE (origin, realm, wg_account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_wg_origin_auth_owner ON wg_origin_authorizations(origin, owner_key)",
    "CREATE INDEX IF NOT EXISTS idx_wg_origin_auth_maint ON wg_origin_authorizations(origin, status, token_expires_at)",
    """
    CREATE TABLE IF NOT EXISTS wg_origin_private_snapshots (
        origin TEXT NOT NULL CHECK (origin != 'prod' AND length(trim(origin)) > 0),
        realm TEXT NOT NULL,
        wg_account_id INTEGER NOT NULL,
        authorization_id TEXT NOT NULL,
        payload_kid TEXT NOT NULL,
        payload_ct TEXT NOT NULL,
        ship_count INTEGER NOT NULL DEFAULT 0,
        fetched_at INTEGER NOT NULL,
        PRIMARY KEY (origin, realm, wg_account_id)
    )
    """,
    # Move existing non-prod authorizations + snapshots out of prod tables into origin-scoped tables
    # so live v0.0.7 prod immediately stops listing undecryptable/read_only staging rows.
    """
    INSERT OR IGNORE INTO wg_origin_authorizations (
        id, origin, wg_application_id_hash, realm, wg_account_id, nickname,
        owner_key, token_kid, token_ct, token_expires_at, token_gen, status,
        last_used_at, last_prolonged_at, prolong_fail_count, first_invalid_at,
        last_transferred_at, lease_owner, lease_until, created_at, updated_at
    )
    SELECT
        id, origin, wg_application_id_hash, realm, wg_account_id, nickname,
        owner_key, token_kid, token_ct, token_expires_at, token_gen, status,
        last_used_at, last_prolonged_at, prolong_fail_count, first_invalid_at,
        last_transferred_at, lease_owner, lease_until, created_at, updated_at
    FROM wg_authorizations
    WHERE origin != 'prod' AND length(trim(origin)) > 0
    """,
    """
    INSERT OR IGNORE INTO wg_origin_private_snapshots (
        origin, realm, wg_account_id, authorization_id, payload_kid, payload_ct, ship_count, fetched_at
    )
    SELECT
        a.origin, s.realm, s.wg_account_id, s.authorization_id, s.payload_kid, s.payload_ct, s.ship_count, s.fetched_at
    FROM wg_private_snapshots s
    JOIN wg_authorizations a
      ON a.id = s.authorization_id
     AND a.realm = s.realm
     AND a.wg_account_id = s.wg_account_id
    WHERE a.origin != 'prod' AND length(trim(a.origin)) > 0
    """,
    """
    DELETE FROM wg_private_snapshots
    WHERE authorization_id IN (SELECT id FROM wg_authorizations WHERE origin != 'prod')
       OR EXISTS (
           SELECT 1 FROM wg_authorizations a
           WHERE a.origin != 'prod'
             AND a.realm = wg_private_snapshots.realm
             AND a.wg_account_id = wg_private_snapshots.wg_account_id
       )
    """,
    "DELETE FROM wg_authorizations WHERE origin != 'prod'",
    # Reconcile any drifted app:<id> owner_keys already linked to Discord in app_accounts
    """
    UPDATE wg_origin_authorizations
    SET owner_key = (
        SELECT a.discord_user_id FROM app_accounts a
        WHERE ('app:' || a.id) = wg_origin_authorizations.owner_key
          AND a.discord_user_id IS NOT NULL AND a.discord_user_id != ''
    )
    WHERE owner_key LIKE 'app:%'
      AND EXISTS (
          SELECT 1 FROM app_accounts a
          WHERE ('app:' || a.id) = wg_origin_authorizations.owner_key
            AND a.discord_user_id IS NOT NULL AND a.discord_user_id != ''
      )
    """,
    # Triggers keep wg_origin_* atomically synchronized even when live v0.0.7 prod mutates app_accounts
    """
    CREATE TRIGGER IF NOT EXISTS trg_app_accounts_link_discord_wg_origin
    AFTER UPDATE OF discord_user_id ON app_accounts
    WHEN NEW.discord_user_id IS NOT NULL AND NEW.discord_user_id != ''
    BEGIN
        UPDATE wg_origin_authorizations
        SET owner_key = NEW.discord_user_id, updated_at = NEW.updated_at
        WHERE owner_key = ('app:' || NEW.id);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_app_accounts_delete_wg_origin
    AFTER DELETE ON app_accounts
    BEGIN
        DELETE FROM wg_origin_private_snapshots
        WHERE authorization_id IN (
            SELECT id FROM wg_origin_authorizations WHERE owner_key = ('app:' || OLD.id)
        );
        DELETE FROM wg_origin_authorizations
        WHERE owner_key = ('app:' || OLD.id);
    END
    """,
)

# Each trigger runs before the first active tracking reference is added, including OAuth binds.
_RESET_INACTIVE_POLL_BASELINE_SQL = """
    UPDATE tracked_accounts SET baseline_seeded = 0
    WHERE realm = NEW.realm AND account_id = NEW.account_id AND baseline_seeded = 1
      AND NOT EXISTS (
          SELECT 1 FROM active_tracked_accounts WHERE realm = NEW.realm AND account_id = NEW.account_id
      );
"""

MIGRATION_V11_SQL = (
    "CREATE INDEX idx_user_bindings_realm_account ON user_bindings(realm, account_id)",
    "CREATE INDEX idx_app_follows_realm_account ON app_follows(realm, account_id)",
    """
    CREATE VIEW active_tracked_accounts AS
    SELECT realm, account_id FROM user_bindings
    UNION ALL
    SELECT realm, account_id FROM tracked_subscriptions WHERE enabled = 1
    UNION ALL
    SELECT realm, account_id FROM app_follows
    """,
    f"""
    CREATE TRIGGER trg_user_bindings_resume_poll BEFORE INSERT ON user_bindings
    BEGIN
        {_RESET_INACTIVE_POLL_BASELINE_SQL}
    END
    """,
    f"""
    CREATE TRIGGER trg_app_follows_resume_poll BEFORE INSERT ON app_follows
    BEGIN
        {_RESET_INACTIVE_POLL_BASELINE_SQL}
    END
    """,
    f"""
    CREATE TRIGGER trg_tracked_subscriptions_begin_poll BEFORE INSERT ON tracked_subscriptions
    WHEN NEW.enabled = 1
    BEGIN
        {_RESET_INACTIVE_POLL_BASELINE_SQL}
    END
    """,
    f"""
    CREATE TRIGGER trg_tracked_subscriptions_resume_poll BEFORE UPDATE OF enabled ON tracked_subscriptions
    WHEN NEW.enabled = 1 AND OLD.enabled = 0
    BEGIN
        {_RESET_INACTIVE_POLL_BASELINE_SQL}
    END
    """,
    "CREATE INDEX idx_live_matches_realm_started ON live_matches(realm, started_at DESC)",
    """
    CREATE INDEX idx_radar_player_match_scores_baseline_period
    ON radar_player_match_scores(model_version, mode, played_at)
    WHERE signal_tier = 'replay_verified' AND is_afk = 0 AND short_game = 0 AND actual_raw_xp > 0
    """,
    "ALTER TABLE daily_snapshots ADD COLUMN base_snapshot_date TEXT",
    "CREATE TABLE radar_shared_players (key TEXT PRIMARY KEY, players_blob BLOB NOT NULL)",
    "ALTER TABLE live_matches ADD COLUMN shared_players_key TEXT REFERENCES radar_shared_players(key)",
    "CREATE INDEX idx_live_matches_shared_players ON live_matches(shared_players_key) WHERE shared_players_key IS NOT NULL",
    """
    CREATE TRIGGER trg_live_matches_release_shared_players_after_update
    AFTER UPDATE OF shared_players_key ON live_matches
    WHEN OLD.shared_players_key IS NOT NULL AND OLD.shared_players_key IS NOT NEW.shared_players_key
    BEGIN
        DELETE FROM radar_shared_players WHERE key = OLD.shared_players_key
          AND NOT EXISTS (SELECT 1 FROM live_matches WHERE shared_players_key = OLD.shared_players_key);
    END
    """,
    """
    CREATE TRIGGER trg_live_matches_release_shared_players_after_delete
    AFTER DELETE ON live_matches
    WHEN OLD.shared_players_key IS NOT NULL
    BEGIN
        DELETE FROM radar_shared_players WHERE key = OLD.shared_players_key
          AND NOT EXISTS (SELECT 1 FROM live_matches WHERE shared_players_key = OLD.shared_players_key);
    END
    """,
)


MIGRATION_V12_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS ship_profiles (
        ship_id INTEGER PRIMARY KEY,
        primary_role TEXT NOT NULL,
        capabilities_json TEXT NOT NULL DEFAULT '[]',
        anti_capabilities_json TEXT NOT NULL DEFAULT '[]',
        optional_slots_json TEXT NOT NULL DEFAULT '{}',
        stats_snapshot_json TEXT NOT NULL DEFAULT '{}',
        playstyle_zh TEXT NOT NULL DEFAULT '',
        playstyle_en TEXT NOT NULL DEFAULT '',
        source_version INTEGER NOT NULL DEFAULT 1,
        updated_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS radar_replay_timelines (
        roster_key TEXT NOT NULL,
        arena_unique_id INTEGER NOT NULL DEFAULT 0,
        uploader_account_db_id INTEGER NOT NULL,
        owner_account_id TEXT NOT NULL,
        timeline_json TEXT NOT NULL,
        signal_flags_json TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (roster_key, arena_unique_id, uploader_account_db_id, owner_account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_radar_replay_timelines_created ON radar_replay_timelines(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_radar_replay_timelines_owner ON radar_replay_timelines(owner_account_id)",
    """
    CREATE TABLE IF NOT EXISTS match_ai_summaries (
        deployment_scope TEXT NOT NULL,
        battle_key TEXT NOT NULL,
        subject_account_db_id INTEGER NOT NULL,
        lang TEXT NOT NULL,
        input_revision TEXT NOT NULL,
        model_id TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        schema_version INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        lease_token TEXT,
        lease_expires_at INTEGER,
        generator_kind TEXT,
        summary_json TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (
            deployment_scope,
            battle_key,
            subject_account_db_id,
            lang,
            input_revision,
            model_id,
            prompt_version,
            schema_version
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_match_ai_summaries_battle ON match_ai_summaries(deployment_scope, battle_key, subject_account_db_id, lang, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_match_ai_summaries_updated ON match_ai_summaries(updated_at)",
)

# Admin console window scans over live_matches by start time.
MIGRATION_V13_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_live_matches_started ON live_matches(started_at)",
)

# Admin console: per-player regeneration lookups scan audit rows by action and time.
MIGRATION_V14_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_audit_action_created ON account_audit_log(action, created_at)",
)

# History rail keyset paging (owner, started_at, id) and daily snapshot retention pruning by date.
MIGRATION_V15_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_live_matches_owner_started_id"
    " ON live_matches(owner_account_id, started_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_daily_snapshots_date ON daily_snapshots(snapshot_date, realm, account_id)",
)

# AI reviews are shared across prod and the staging replica (one scope, see llm_summary.AI_SUMMARY_SCOPE).
# Fold finished staging reviews into the shared scope; staging rows stay (additive) but are no longer read.
# A prod row with the same key that holds no LLM review (cooldown / expired or released pending) takes the
# staging review; prod reviews and live prod leases are never touched.
_V16_STAGING_MATCH = """
      FROM match_ai_summaries st
     WHERE st.deployment_scope <> 'prod' AND st.status = 'ready' AND st.generator_kind = 'llm'
       AND st.summary_json IS NOT NULL
       AND st.battle_key = match_ai_summaries.battle_key
       AND st.subject_account_db_id = match_ai_summaries.subject_account_db_id
       AND st.lang = match_ai_summaries.lang AND st.input_revision = match_ai_summaries.input_revision
       AND st.model_id = match_ai_summaries.model_id AND st.prompt_version = match_ai_summaries.prompt_version
       AND st.schema_version = match_ai_summaries.schema_version
     ORDER BY st.updated_at DESC LIMIT 1
"""
MIGRATION_V16_SQL: tuple[str, ...] = (
    f"""
    UPDATE match_ai_summaries
       SET status = 'ready', lease_token = NULL, lease_expires_at = NULL, generator_kind = 'llm',
           summary_json = (SELECT st.summary_json {_V16_STAGING_MATCH}),
           updated_at = (SELECT st.updated_at {_V16_STAGING_MATCH})
     WHERE deployment_scope = 'prod'
       AND NOT (generator_kind = 'llm' AND summary_json IS NOT NULL)
       AND NOT (status = 'pending' AND COALESCE(lease_expires_at, 0) > CAST(strftime('%s', 'now') AS INTEGER))
       AND EXISTS (SELECT 1 {_V16_STAGING_MATCH})
    """,
    """
    INSERT OR IGNORE INTO match_ai_summaries (
        deployment_scope, battle_key, subject_account_db_id, lang, input_revision, model_id,
        prompt_version, schema_version, status, lease_token, lease_expires_at, generator_kind,
        summary_json, created_at, updated_at
    )
    SELECT 'prod', battle_key, subject_account_db_id, lang, input_revision, model_id,
           prompt_version, schema_version, status, NULL, NULL, generator_kind,
           summary_json, created_at, updated_at
      FROM match_ai_summaries
     WHERE deployment_scope <> 'prod' AND status = 'ready' AND generator_kind = 'llm'
       AND summary_json IS NOT NULL
    """,
)

MIGRATION_V17_SQL: tuple[str, ...] = (
    "ALTER TABLE ship_population_baselines ADD COLUMN xp_sample_players INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ship_population_baselines ADD COLUMN xp_total_battles INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ship_population_baselines ADD COLUMN avg_raw_xp REAL NOT NULL DEFAULT 0.0",
    "ALTER TABLE ship_population_baselines ADD COLUMN avg_base_xp REAL NOT NULL DEFAULT 0.0",
    """
    CREATE TABLE IF NOT EXISTS vortex_sampled_accounts (
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        sampled_at INTEGER NOT NULL,
        PRIMARY KEY (realm, account_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_vortex_sampled_at ON vortex_sampled_accounts(sampled_at)",
)

# Private per-account notebook on players met in battle. No foreign key on purpose: an older build sharing
# the database would cascade-delete notes it does not know about when it links and removes an account.
MIGRATION_V18_SQL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS player_notes (
        app_account_id TEXT NOT NULL,
        realm TEXT NOT NULL,
        account_id INTEGER NOT NULL,
        nickname TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        entries_json TEXT NOT NULL DEFAULT '[]',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (app_account_id, realm, account_id)
    )
    """,
)

MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: MIGRATION_V1_SQL,
    2: MIGRATION_V2_SQL,
    3: MIGRATION_V3_SQL,
    4: MIGRATION_V4_SQL,
    5: MIGRATION_V5_SQL,
    6: MIGRATION_V6_SQL,
    7: MIGRATION_V7_SQL,
    8: MIGRATION_V8_SQL,
    9: MIGRATION_V9_SQL,
    10: MIGRATION_V10_SQL,
    11: MIGRATION_V11_SQL,
    12: MIGRATION_V12_SQL,
    13: MIGRATION_V13_SQL,
    14: MIGRATION_V14_SQL,
    15: MIGRATION_V15_SQL,
    16: MIGRATION_V16_SQL,
    17: MIGRATION_V17_SQL,
    18: MIGRATION_V18_SQL,
}


class DatabaseManager:
    """Owns the single SQLite WAL file + Honker queues."""

    def __init__(self, db_path: Path, watch_interval_ms: int = 25, *, compact_history: bool = False) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.watch_interval_ms = watch_interval_ms
        self.compact_history = compact_history
        self._db: honker.Database | None = None
        self.poll_queue: honker.Queue | None = None
        self.match_queue: honker.Queue | None = None
        self.render_queue: honker.Queue | None = None
        self.postgame_queue: honker.Queue | None = None
        self.ai_summary_queue: honker.Queue | None = None

    @property
    def db(self) -> honker.Database:
        if self._db is None:
            raise RuntimeError("DatabaseManager is not opened yet. Call open() first.")
        return self._db

    def open(self) -> DatabaseManager:
        if self._db is not None:
            return self

        # Check schema version and take WAL-consistent backup BEFORE honker.open()!
        # Opening and closing Python's libsqlite3 on the same file AFTER honker.open()
        # drops honker's POSIX fcntl WAL-index locks on Linux (causing disk I/O errors).
        self._pre_open_backup_if_needed()

        self._db = honker.open(
            str(self.db_path),
            max_readers=8,
            watcher_poll_interval_ms=self.watch_interval_ms,
        )

        mode = str(self._db.query("PRAGMA journal_mode")[0]["journal_mode"]).lower()
        if mode != "wal":
            logger.warning("Expected SQLite WAL mode, got {}", mode)
        with self._db.transaction() as tx:
            tx.execute("PRAGMA foreign_keys=ON")

        self._run_migrations()

        # Construct queues outside any transaction (Honker requirement)
        self.poll_queue = self._db.queue("wows_poll", visibility_timeout_s=120, max_attempts=6)
        self.match_queue = self._db.queue("wows_match", visibility_timeout_s=120, max_attempts=6)
        self.render_queue = self._db.queue("wows_render", visibility_timeout_s=180, max_attempts=5)
        self.postgame_queue = self._db.queue("wows_postgame", visibility_timeout_s=90, max_attempts=40)
        self.ai_summary_queue = self._db.queue("wows_ai_summary", visibility_timeout_s=120, max_attempts=4)
        return self

    def _pre_open_backup_if_needed(self) -> None:
        """Take a WAL-consistent online SQLite backup BEFORE honker opens the DB."""
        if not self.db_path.exists():
            return
        src = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            row = src.execute("PRAGMA user_version").fetchone()
            current = int(row[0]) if row else 0
            if current <= 0 or current >= SCHEMA_VERSION:
                return
            backup_path = self.db_path.with_suffix(f".db.v{current}.{int(time.time())}.bak")
            dst = sqlite3.connect(str(backup_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
            os.chmod(backup_path, 0o600)
            logger.info("Created WAL-consistent SQLite backup at {}", backup_path)
            self._prune_old_backups(keep=5)
        finally:
            src.close()

    def _prune_old_backups(self, *, keep: int = 5) -> None:
        pattern = f"{self.db_path.stem}.db.v*.bak"
        backups = [p for p in self.db_path.parent.glob(pattern) if p.is_file()]
        backups.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        for old_backup in backups[keep:]:
            try:
                old_backup.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Failed to remove old SQLite backup {}: {}", old_backup, exc)

    def _run_migrations(self) -> None:
        rows = self.db.query("PRAGMA user_version")
        current = int(rows[0]["user_version"]) if rows else 0
        if current > SCHEMA_VERSION:
            logger.warning(
                "Database schema v{} is newer than supported v{}; continuing without migrating",
                current,
                SCHEMA_VERSION,
            )
            return
        if current == SCHEMA_VERSION:
            return

        for target_ver in range(current + 1, SCHEMA_VERSION + 1):
            stmts = MIGRATIONS[target_ver]
            with self.db.transaction() as tx:
                # A replica may have migrated the shared database while we waited for the writer.
                if int(tx.query("PRAGMA user_version")[0]["user_version"]) >= target_ver:
                    continue
                logger.info("Applying SQLite schema migration v{} to {}", target_ver, self.db_path)
                for stmt in stmts:
                    tx.execute(stmt)
                tx.execute(f"PRAGMA user_version = {target_ver}")

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None
            self.poll_queue = None
            self.match_queue = None
            self.render_queue = None
            self.postgame_queue = None
            self.ai_summary_queue = None
