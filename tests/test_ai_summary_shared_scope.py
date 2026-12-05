"""AI reviews are shared between prod and the staging (dev) replica on the same SQLite DB."""

from __future__ import annotations

import json
from pathlib import Path

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.schema import MIGRATION_V16_SQL, DatabaseManager
from wows_bot.services.llm_summary import AI_SUMMARY_SCOPE, LLMSummaryService


def _insert(accounts: AccountsRepository, scope: str, *, kind: str = "llm", status: str = "ready") -> None:
    with accounts.db.transaction() as tx:
        tx.execute(
            """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
                   input_revision, model_id, prompt_version, schema_version, status, lease_token,
                   lease_expires_at, generator_kind, summary_json, created_at, updated_at)
               VALUES (?, 'bk', 1001, 'zh', 'r1', 'm', 'p', 1, ?, 'tok', 9999999999, ?, ?, 1, 2)""",
            [scope, status, kind, json.dumps({"headline": scope})],
        )


def test_service_scope_ignores_wg_auth_origin() -> None:
    svc = LLMSummaryService(enabled=False, base_url="", api_key="", model="m")
    assert svc.deployment_scope == AI_SUMMARY_SCOPE == "prod"


def test_v16_folds_staging_reviews_into_shared_scope(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "s.db").open()
    accounts = AccountsRepository(dbm)
    _insert(accounts, "staging")
    with accounts.db.transaction() as tx:
        for stmt in MIGRATION_V16_SQL:
            tx.execute(stmt)
    got = accounts.get_latest_llm_summary(
        deployment_scope=AI_SUMMARY_SCOPE, battle_keys=["bk"], subject_account_db_id=1001, lang="zh"
    )
    assert got is not None and got["summary"]["headline"] == "staging"
    row = accounts.db.query("SELECT lease_token FROM match_ai_summaries WHERE deployment_scope = 'prod'")[0]
    assert row["lease_token"] is None


def test_v16_keeps_existing_prod_review(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "s.db").open()
    accounts = AccountsRepository(dbm)
    _insert(accounts, "prod")
    _insert(accounts, "staging")
    with accounts.db.transaction() as tx:
        for stmt in MIGRATION_V16_SQL:
            tx.execute(stmt)
    rows = accounts.db.query("SELECT summary_json FROM match_ai_summaries WHERE deployment_scope = 'prod'")
    assert [json.loads(r["summary_json"])["headline"] for r in rows] == ["prod"]


def test_headline_normalized_to_clause_comma_clause() -> None:
    from wows_bot.services.llm_summary import _normalize_headline

    assert _normalize_headline("中期连点战列, 吾妻烤成烧烤摊！", "zh") == "中期连点战列，吾妻烤成烧烤摊"
    assert _normalize_headline("中期连点战列 吾妻烤成烧烤摊", "zh") == "中期连点战列，吾妻烤成烧烤摊"
    assert _normalize_headline("中期连点战列，吾妻烤成烧烤摊", "zh") == "中期连点战列，吾妻烤成烧烤摊"
    assert _normalize_headline("Grilled them all, nobody paid!", "en") == "Grilled them all, nobody paid"


def test_v16_fills_prod_row_without_a_review(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "s.db").open()
    accounts = AccountsRepository(dbm)
    _insert(accounts, "prod", kind="deterministic_v2", status="failed_cooldown")
    with accounts.db.transaction() as tx:
        tx.execute("UPDATE match_ai_summaries SET summary_json = NULL, lease_expires_at = 0")
    _insert(accounts, "staging")
    with accounts.db.transaction() as tx:
        for stmt in MIGRATION_V16_SQL:
            tx.execute(stmt)
    got = accounts.get_latest_llm_summary(
        deployment_scope=AI_SUMMARY_SCOPE, battle_keys=["bk"], subject_account_db_id=1001, lang="zh"
    )
    assert got is not None and got["summary"]["headline"] == "staging"


def test_v16_never_touches_a_live_prod_lease(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "s.db").open()
    accounts = AccountsRepository(dbm)
    _insert(accounts, "prod", kind="", status="pending")
    with accounts.db.transaction() as tx:
        tx.execute("UPDATE match_ai_summaries SET summary_json = NULL, generator_kind = NULL")
    _insert(accounts, "staging")
    with accounts.db.transaction() as tx:
        for stmt in MIGRATION_V16_SQL:
            tx.execute(stmt)
    row = accounts.db.query("SELECT status, lease_token FROM match_ai_summaries WHERE deployment_scope = 'prod'")[0]
    assert row["status"] == "pending" and row["lease_token"] == "tok"
