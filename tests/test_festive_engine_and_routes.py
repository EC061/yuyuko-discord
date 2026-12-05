"""Tests for Festive 15.11 catalog, Snowflakes, Santa Simulator, Smart Acquisition Optimizer, and API routes."""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from wows_bot.api.app import ApiContainer, create_api_app
from wows_bot.clients.wg_api import WGApiClient
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository, ShipMeta
from wows_bot.db.schema import DatabaseManager
from wows_bot.db.wg_auth_repo import WgAuthRepository
from wows_bot.services.auth import AuthService
from wows_bot.services.events import EventBus
from wows_bot.services.festive.catalog import FestiveCatalogLoader
from wows_bot.services.festive.engine import (
    Mulberry32,
    compute_effective_pool_rates,
    compute_snowflakes,
    exact_expected_crate_dubs_for_target,
    format_minor_currency,
    optimal_token_allocation,
    optimize_acquisition,
    parse_major_to_minor,
    simulate_containers,
)
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.mailer import MailerService
from wows_bot.services.queries import QueryService
from wows_bot.services.radar import RadarService
from wows_bot.services.wg_auth import WgAuthService
from wows_bot.tools.validate_festive_catalog import validate_catalog

TEST_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")


def _load_catalog() -> dict:
    return FestiveCatalogLoader().get_season("15.11")


# ---------------------------------------------------------------------------
# 1. Catalog Integrity & Exact 15.11 Reference Snowflake Totals
# ---------------------------------------------------------------------------
def test_catalog_validation_and_reference_snowflakes() -> None:
    catalog = _load_catalog()
    assert validate_catalog(catalog) == []

    pools = catalog["santa_pools"]
    assert len(pools["rare"]) == 42
    assert len(pools["uncommon"]) == 53
    assert len(pools["common"]) == 48
    assert len(pools["rare"]) + len(pools["uncommon"]) + len(pools["common"]) == 143

    # Verify live 15.11 (NY2027) Golden Gift pool & real New Jersey BF ship ID
    gg = catalog["nested_containers"]["golden_gift"]
    fb = catalog["fallback_ships"]
    assert {fb[str(sid)]["name_en"] for sid in gg["ship_groups"]["standard"]["ship_ids"]} == {
        "Tōgasa",
        "Latouche-Tréville",
        "Rodina",
    }
    assert {fb[str(sid)]["name_en"] for sid in gg["ship_groups"]["golden"]["ship_ids"]} == {
        "Somers G",
        "Tōgasa G",
        "Rodina G",
        "Tywysog Cymru",
    }
    assert gg["exhaustion_branch"]["ship_id"] == 3298768880
    assert fb["3298768880"]["name_en"] == "New Jersey BF"
    assert fb["3298768880"]["name_zh"] == "新泽西·战铸"

    # Exact reference screenshot totals:
    # T5=24, T6=38, T7=44, T8=60, T9=34, T10=36, T11=6 => 242 ships
    # Coal = 24*700 + 38*750 + 44*800 = 16,800 + 28,500 + 35,200 = 80,500
    # Steel = 60*70 + 34*80 + 6*200 = 4,200 + 2,720 + 1,200 = 8,120
    # Tokens = 36
    tier_counts = {5: 24, 6: 38, 7: 44, 8: 60, 9: 34, 10: 36, 11: 6}
    sf = compute_snowflakes(catalog, tier_counts=tier_counts, total_port_ships=242, clan_coal_pct=10, clan_steel_pct=10)
    assert sf["resources"]["coal"]["base"] == 80500
    assert sf["resources"]["steel"]["base"] == 8120
    assert sf["resources"]["festive_tokens"] == 36
    coal_tiers = {row["pct"]: row["total"] for row in sf["resources"]["coal"]["bonus_tiers"]}
    steel_tiers = {row["pct"]: row["total"] for row in sf["resources"]["steel"]["bonus_tiers"]}
    assert coal_tiers[5] == 84525
    assert coal_tiers[7] == 86135
    assert coal_tiers[10] == 88550
    assert steel_tiers[5] == 8526
    assert steel_tiers[7] == 8688
    # Published 15.11 fast-clear bracket at 100 ships => 4 extra clears per 1000 BXP
    sf_100 = compute_snowflakes(catalog, tier_counts={10: 100}, total_port_ships=100)
    assert sf_100["fast_clear"]["extra_clears_per_1000_bxp"] == 4


# ---------------------------------------------------------------------------
# 2. Proportional Rollover, Minor-Unit Currency Formatting & Deterministic Sim
# ---------------------------------------------------------------------------
def test_proportional_rollover_currency_and_deterministic_simulation() -> None:
    catalog = _load_catalog()

    # When Common pool is exhausted (0 remaining), Ultra's 20% Common weight rolls proportionally
    # into Uncommon (9%) and Rare (3%) -> 3:1 ratio => Uncommon = 24.0%, Rare = 8.0%!
    rates = compute_effective_pool_rates(
        catalog,
        "santas_ultra_gift",
        {"common": 0, "uncommon": 10, "rare": 10},
    )
    assert abs(rates["pools"]["common"]["effective_rate"] - 0.0) < 1e-9
    assert abs(rates["pools"]["uncommon"]["effective_rate"] - 0.24) < 1e-6
    assert abs(rates["pools"]["rare"]["effective_rate"] - 0.08) < 1e-6

    # Integer minor units: USD exponent=2, JPY exponent=0
    assert parse_major_to_minor("149.99", 2) == 14999
    assert parse_major_to_minor("15000", 0) == 15000
    assert format_minor_currency(15000, catalog["currencies"]["JPY"]) == "¥15,000"
    assert format_minor_currency(14999, catalog["currencies"]["USD"]) == "$149.99"

    # Deterministic Mulberry32 output matching TS worker
    rng = Mulberry32(1337)
    assert [rng.next_uint32() for _ in range(5)] == [
        792042790,
        815997621,
        3480950701,
        2764880138,
        1850162886,
    ]

    sim_a = simulate_containers(
        catalog,
        owned_ship_ids=set(),
        box_counts={"santas_ultra_gift": 20},
        trials=500,
        seed=42,
    )
    sim_b = simulate_containers(
        catalog,
        owned_ship_ids=set(),
        box_counts={"santas_ultra_gift": 20},
        trials=500,
        seed=42,
    )
    assert sim_a["summary"]["total_ships"] == sim_b["summary"]["total_ships"]
    assert sim_a["summary"]["total_ships"]["mean"] == 6.744
    assert sim_a["summary"]["golden_gifts"]["mean"] == 3.718

    # Reinvestment with initial_doubloons, pool_completion, and duplicate-ship steel parity with TS
    all_santa_only = sorted(
        int(s["ship_id"]) for pk in ("common", "uncommon", "rare") for s in catalog["santa_pools"][pk]
    )
    sim_reinv = simulate_containers(
        catalog,
        owned_ship_ids=set(all_santa_only[:120]),
        box_counts={"santas_mega_gift": 120},
        reinvest_doubloons=True,
        initial_doubloons=1100,
        trials=300,
        seed=77,
    )
    assert sim_reinv["initial_doubloons"] == 1100
    assert sim_reinv["summary"]["total_ships"]["mean"] == 21.61
    assert sim_reinv["summary"]["duplicate_santa_ships"]["mean"] == 1.3
    assert sim_reinv["summary"]["steel_from_duplicates"]["mean"] == 1625.0
    assert sim_reinv["summary"]["doubloons"]["mean"] == 808.333
    assert sim_reinv["summary"]["reinvested_boxes"]["mean"] == 15.423
    assert sim_reinv["pool_completion"]["santa_cleared_prob"] == 0.52
    # Conservation identity: initial + gross - spent == net remaining
    assert abs(
        1100 + sim_reinv["summary"]["doubloons_gross"]["mean"] - sim_reinv["summary"]["doubloons_spent"]["mean"]
        - sim_reinv["summary"]["doubloons"]["mean"]
    ) < 0.01

    # Exhausting all Golden Gift ships awards Battle Forged containers (50% New Jersey BF, pity 3, 2500 Steel dup comp)
    golden_cfg = catalog["nested_containers"]["golden_gift"]
    all_golden_ids = set()
    for grp in golden_cfg["ship_groups"].values():
        all_golden_ids.update(int(sid) for sid in grp["ship_ids"])
    sim_bf = simulate_containers(
        catalog,
        owned_ship_ids=all_golden_ids,
        box_counts={"santas_ultra_gift": 60},
        trials=400,
        seed=99,
    )
    assert sim_bf["summary"]["battle_forged_opened"]["mean"] > 0.5
    assert sim_bf["summary"]["battle_forged_ships"]["mean"] > 0.3

    # Zero remaining ships optimizer guard: spends $0 and recommends 0 boxes when pools complete
    bf_id = int(catalog["nested_containers"]["golden_gift"]["exhaustion_branch"]["ship_id"])
    all_santa_ids = {
        int(s["ship_id"]) for pk in ("common", "uncommon", "rare") for s in catalog["santa_pools"][pk]
    } | all_golden_ids
    # Only New Jersey BF left: the plan buys nothing for it alone (scorer can't value Battle Forged
    # odds) and flags it, so the desktop points to the New Jersey BF calculator.
    opt_bf_only = optimize_acquisition(
        catalog,
        owned_ship_ids=all_santa_ids,
        wallet={"cash_budget_minor": 10000, "doubloons": 18750, "coal": 0, "steel": 0},
        currency="USD",
        payment_path="real_money",
    )
    assert opt_bf_only["ledger"]["upfront_cash_minor"] == 0
    assert opt_bf_only["steps"][4]["bf_only_remaining"] is True
    assert opt_bf_only["steps"][4]["recommended_boxes"]["santas_mega_gift"] == 0

    opt_done = optimize_acquisition(
        catalog,
        owned_ship_ids=all_santa_ids | {bf_id},
        wallet={"cash_budget_minor": 10000, "doubloons": 18750, "coal": 0, "steel": 0},
        currency="USD",
        payment_path="real_money",
    )
    assert opt_done["ledger"]["upfront_cash_minor"] == 0
    assert opt_done["steps"][4]["bf_only_remaining"] is False
    assert opt_done["steps"][4]["recommended_boxes"]["santas_mega_gift"] == 0
    assert opt_done["steps"][4]["recommended_boxes"]["santas_ultra_gift"] == 0


# ---------------------------------------------------------------------------
# 3. Token Allocation Counterexample (5 Tokens + Gift Pity 99) & Optimizer Rules
# ---------------------------------------------------------------------------
def test_token_allocation_pity_counterexample_and_optimizer_rules() -> None:
    catalog = _load_catalog()

    # Normal pity (0, 0) with 5 tokens -> 1 Mega strictly beats 5 Gifts
    alloc_normal = optimal_token_allocation(tokens=5, gift_pity=0, mega_pity=0, remaining_ships=30)
    assert alloc_normal["mega_boxes"] == 1 and alloc_normal["gift_boxes"] == 0

    # Counterexample: Gift pity at 99/100 with 5 tokens -> 1 Gift guarantees a ship immediately!
    alloc_pity99 = optimal_token_allocation(tokens=5, gift_pity=99, mega_pity=0, remaining_ships=30)
    assert alloc_pity99["gift_boxes"] == 5 and alloc_pity99["mega_boxes"] == 0
    assert alloc_pity99["open_gift_first"] == 1
    assert alloc_pity99["reason"] == "gift_pity_imminent"

    # Exact expected crate cost DP
    cost_rare = exact_expected_crate_dubs_for_target(
        weights_bp=(1200, 300, 100),
        pity_limit=15,
        unit_dub_cost=1250.0,
        counts=(10, 10, 10),
        target_pool_idx=2,
        current_pity=0,
    )
    assert cost_rare > 10000

    # Optimizer: Birthday 75,000 Dub cap, separate 25% coupons, Steel guardrail, Claim-Before-Reset RB warning
    opt = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        sold_tech_tree_ships=[
            {"ship_id": 4180596432, "name_en": "Des Moines", "name_zh": "得梅因", "tier": 10, "rebuy_credits": 18_000_000}
        ],
        wallet={
            "cash_budget_minor": 30000,
            "doubloons": 5000,
            "coal": 500000,
            "steel": 60000,
            "credits": 50000000,
            "free_xp": 800000,
            "research_points": 20000,
            "community_tokens": 20000,
            "festive_tokens": 10,
            "has_resource_coupon_25": True,
            "has_doubloon_coupon_25": True,
        },
        currency="USD",
        goal="max_ships",
        payment_path="real_money",
        birthday_coupon_mode="doubloon_topup",
        birthday_topup_dubs=999_999,  # Must be clamped to official 75,000 cap!
        allow_steel_scrub=False,
        allow_steel_to_coal=False,
        include_rb_reset_advice=True,
        rb_has_double_bonus=True,
    )
    assert len(opt["steps"]) == 5
    step1, step2, _step3, step4, step5 = opt["steps"]
    assert step1["rb_reset_guidance"] is not None
    assert step1["rb_reset_guidance"]["claim_before_reset_required"] is True
    assert "snowflake" in step1["rb_reset_guidance"]["warning_en"].lower()
    assert len(step2["actions"]) > 0  # Coal scrubbing recommended
    assert step2["steel_guardrail"]["steel_to_coal_enabled"] is False
    assert step2["steel_guardrail"]["steel_scrub_enabled"] is False
    assert step2["steel_guardrail"]["steel_converted_to_coal"] == 0
    assert step4["tokens_available"] == 11  # 10 starting + 1 from sold T10 Des Moines credit rebuy!
    assert step5["birthday_bonus_doubloons"] <= 75000

    # $400 USD budget with Birthday 100% Top-Up explicitly splits birthday-covered vs regular cash crates
    opt_400 = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 40000, "doubloons": 12154, "coal": 0, "steel": 0, "festive_tokens": 10},
        currency="USD",
        goal="clear_pool",
        payment_path="real_money",
        birthday_coupon_mode="doubloon_topup",
    )
    st5_400 = opt_400["steps"][4]
    pb = st5_400["purchase_breakdown"]
    assert st5_400["recommended_route"] == "birthday_topup_mega"
    assert pb["birthday_covered"]["used"] is True
    assert pb["birthday_covered"]["hit_cap"] is True
    assert pb["birthday_covered"]["base_doubloons"] == 75000
    assert pb["birthday_covered"]["bonus_doubloons"] == 75000
    assert pb["birthday_covered"]["cash_minor"] == 29997
    assert pb["regular_cash_crates"]["cash_minor"] > 0
    assert pb["regular_cash_crates"]["total_boxes"] > 0
    assert pb["birthday_covered"]["cash_minor"] + pb["regular_cash_crates"]["cash_minor"] == opt_400["ledger"]["upfront_cash_minor"]
    assert opt_400["ledger"]["upfront_cash_minor"] <= 40000
    assert abs(st5_400["expected_total_ships"] - (st5_400["expected_regular_ships"] + st5_400["expected_golden_ships"])) < 0.02

    # F2P token-only plan: $0 cash, 0 Dubs, 5 tokens -> 1 free Mega included in expected_total_ships!
    opt_f2p = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 0, "doubloons": 0, "coal": 0, "steel": 0, "festive_tokens": 5},
        currency="USD",
        payment_path="real_money",
    )
    st5_f2p = opt_f2p["steps"][4]
    assert st5_f2p["recommended_boxes"]["santas_mega_gift"] == 1
    assert st5_f2p["expected_regular_ships"] > 0.15
    assert st5_f2p["expected_total_ships"] > 0.15

    # $2 budget with 0 existing Dubs must NOT charge cash for a 0-crate top-up
    opt_tiny = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 200, "doubloons": 0, "coal": 0, "steel": 0},
        currency="USD",
        payment_path="real_money",
        birthday_coupon_mode="doubloon_topup",
    )
    assert opt_tiny["ledger"]["upfront_cash_minor"] == 0

    # $315 with Ultra pity=6 fills remainder ($15.03) with mixed 1x Ultra ($10) + 1x Mega ($5)
    opt_315 = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 31500, "doubloons": 0, "coal": 0, "steel": 0},
        currency="USD",
        pity_counters={"santas_ultra_gift": 6},
        payment_path="real_money",
        birthday_coupon_mode="doubloon_topup",
    )
    pb_315 = opt_315["steps"][4]["purchase_breakdown"]
    assert pb_315["regular_cash_crates"]["cash_minor"] == 1500
    assert pb_315["regular_cash_crates"]["total_boxes"] == 2

    # Eligible cash_bundle birthday mode must NEVER double-count cash across birthday_covered & regular_cash_crates
    import copy

    cat_elig = copy.deepcopy(catalog)
    for b in cat_elig["containers"]["santas_mega_gift"]["cash_bundles"]:
        if b["id"] == "mega_cash_5":
            b["birthday_eligible_currencies"] = ["USD"]
    opt_cb = optimize_acquisition(
        cat_elig,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 3000, "doubloons": 0, "coal": 0, "steel": 0},
        currency="USD",
        payment_path="real_money",
        birthday_coupon_mode="cash_bundle",
    )
    pb_cb = opt_cb["steps"][4]["purchase_breakdown"]
    assert pb_cb["birthday_covered"]["used"] is True
    assert pb_cb["birthday_covered"]["cash_minor"] == 2250
    assert pb_cb["regular_cash_crates"]["cash_minor"] == 500
    assert pb_cb["birthday_covered"]["cash_minor"] + pb_cb["regular_cash_crates"]["cash_minor"] == opt_cb["ledger"]["upfront_cash_minor"]

    # Mega pity=14 (1 open left to regular pity) -> that 1 Mega cannot roll Golden Gift
    opt_pity14 = optimize_acquisition(
        catalog,
        owned_ship_ids=set(),
        wallet={"cash_budget_minor": 0, "doubloons": 1250, "coal": 0, "steel": 0},
        currency="USD",
        pity_counters={"santas_mega_gift": 14},
        payment_path="doubloons",
    )
    assert opt_pity14["steps"][4]["expected_golden_ships"] == 0.0
    assert opt_pity14["steps"][4]["expected_regular_ships"] == 1.0


# ---------------------------------------------------------------------------
# 4. End-to-End FastAPI Routes: /festive/snapshot, /simulate, /optimize, /preferences/currency
# ---------------------------------------------------------------------------
def test_festive_and_currency_api_routes(tmp_path: Path) -> None:
    settings = Settings(
        db_path=tmp_path / "festive_api.db",
        api_enabled=True,
        jwt_secret="test-secret-at-least-32-chars-long-for-hmac",
        registration_mode="open",
        api_public_url="https://stats.example.com",
        wg_application_id="test_wg_key",
        wg_openid_enabled=True,
        wg_token_keys=f"k1:{TEST_KEY}",
    )
    dbm = DatabaseManager(settings.db_path).open()
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    wg_repo = WgAuthRepository(dbm)
    wg = WGApiClient(settings.wg_application_id, rate_per_sec=200.0)
    yuyuko = YuyukoRankClient("https://example.invalid", enabled=False)
    queries = QueryService(repo, wg, yuyuko)
    events = EventBus()
    mailer = MailerService(settings, send_hook=None)
    auth = AuthService(settings, accounts, mailer)
    radar = RadarService(repo, accounts, wg, events)
    wg_auth = WgAuthService(settings, wg_repo, wg, events=events)
    festive = FestiveService(repo, wg, wg_auth)
    container = ApiContainer(
        settings=settings,
        repo=repo,
        accounts=accounts,
        auth=auth,
        queries=queries,
        radar=radar,
        events=events,
        wg_auth=wg_auth,
        festive=festive,
    )
    client = TestClient(create_api_app(container))
    try:
        repo.upsert_ships(
            [
                ShipMeta(1001, "T5Ship", "五级船", 5, "Cruiser", "usa", False, False, "", "", ""),
                ShipMeta(1002, "T8Ship", "八级船", 8, "Battleship", "usa", False, False, "", "", ""),
                ShipMeta(1003, "T10Ship", "十级船", 10, "Destroyer", "usa", False, False, "", "", ""),
            ]
        )
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": "festive@example.com", "password": "strongpassword123", "display_name": "FestiveUser"},
        )
        assert reg.status_code in (200, 201)
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "festive@example.com", "password": "strongpassword123"},
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        acc = accounts.get_account_by_email("festive@example.com")
        assert acc is not None
        repo.bind_account(discord_user_id=acc.binding_owner_id, realm="na", account_id=555123, nickname="FestiveCap")

        # Currency preference sync via PUT /api/v1/preferences/currency + reflected in /auth/me
        cur_res = client.put("/api/v1/preferences/currency", headers=headers, json={"currency": "EUR"})
        assert cur_res.status_code == 200
        assert cur_res.json()["currency"] == "EUR"
        me_res = client.get("/api/v1/auth/me", headers=headers)
        assert me_res.status_code == 200
        assert me_res.json()["preferred_currency"] == "EUR"

        # Mock WG public stats for approximate snapshot
        wg.get_account_clan = AsyncMock(return_value={"tag": "SQ8"})
        wg.get_accounts_info_batch = AsyncMock(
            return_value={555123: {"nickname": "FestiveCap", "hidden_profile": False}}
        )
        wg.get_account_ships_stats = AsyncMock(
            return_value=[{"ship_id": 1001}, {"ship_id": 1002}, {"ship_id": 1003}]
        )

        snap = client.get("/api/v1/festive/snapshot", headers=headers)
        assert snap.status_code == 200
        sbody = snap.json()
        assert sbody["target"]["mode"] == "approximate"
        assert sbody["snowflakes"]["resources"]["coal"]["base"] == 700
        assert sbody["snowflakes"]["resources"]["steel"]["base"] == 70
        assert sbody["snowflakes"]["resources"]["festive_tokens"] == 1

        sim = client.post(
            "/api/v1/festive/simulate",
            headers=headers,
            json={"box_counts": {"santas_mega_gift": 15}, "trials": 500, "seed": 123},
        )
        assert sim.status_code == 200
        assert sim.json()["summary"]["total_ships"]["p50"] >= 1

        opt = client.post(
            "/api/v1/festive/optimize",
            headers=headers,
            json={
                "currency": "EUR",
                "wallet": {"coal": 250000, "steel": 10000, "doubloons": 5000, "cash_budget_minor": 10000},
                "birthday_coupon_mode": "doubloon_topup",
                "birthday_topup_dubs": 75000,
            },
        )
        assert opt.status_code == 200
        assert opt.json()["currency"] == "EUR"
        assert len(opt.json()["steps"]) == 5
        assert "purchase_breakdown" in opt.json()["steps"][4]
    finally:
        dbm.close()


def test_snapshot_battle_forged_ship_ownership_and_fallback_name(tmp_path: Path) -> None:
    from wows_bot.services.festive.port_resolver import ResolvedPort

    dbm = DatabaseManager(tmp_path / "bf.db").open()
    try:
        festive = FestiveService(Repository(dbm), AsyncMock(), None)
        catalog = _load_catalog()
        bf = catalog["nested_containers"]["golden_gift"]["exhaustion_branch"]

        def port(excluded: list[dict]) -> ResolvedPort:
            return ResolvedPort(
                realm="na", account_id=1, nickname="Cap", clan_tag=None, mode="authorized", auth_status="active",
                stale=False, fetched_at=0, cache_ttl_s=0, ship_ids=[], excluded=excluded, sold_tech_tree_ids=[],
                currencies=None,
            )

        def bf_card(excluded: list[dict]) -> dict:
            snap = festive._hydrate_snapshot(
                catalog=catalog, port=port(excluded), clan_coal_pct=None, clan_steel_pct=None, clan_rp_pct=None
            )
            return snap["santa_pool"]["battle_forged_ship"]

        # Catalog fallback_ships provides official metadata, and an "unknown" port id still counts as owned.
        unowned = bf_card([])
        assert unowned["ship_id"] == bf["ship_id"] == 3298768880
        assert unowned["name_en"] == bf["ship_name_en"] == "New Jersey BF"
        assert unowned["owned"] is False
        assert bf_card([{"ship_id": bf["ship_id"], "reason": "unknown"}])["owned"] is True
        # Rentals or other exclusions never count as owned.
        assert bf_card([{"ship_id": bf["ship_id"], "reason": "rental"}])["owned"] is False
    finally:
        dbm.close()
