"""Pure mathematical engine for Festive Snowflakes, Santa Pool rollover, Monte Carlo simulation, and acquisition optimization."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

MAX_SIM_TRIALS = 10_000
MAX_SIM_BOXES = 500
MAX_SIM_TOTAL_OPENS = 250_000
MAX_DP_STATES = 200_000

POOL_KEYS: tuple[str, str, str] = ("common", "uncommon", "rare")


class Mulberry32:
    """Deterministic 32-bit PRNG mirrored identically in TypeScript for cross-language parity."""

    __slots__ = ("_state",)

    def __init__(self, seed: int) -> None:
        self._state = seed & 0xFFFFFFFF

    def next_uint32(self) -> int:
        self._state = (self._state + 0x6D2B79F5) & 0xFFFFFFFF
        t = self._state
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return (t ^ (t >> 14)) & 0xFFFFFFFF

    def rand_int(self, upper_exclusive: int) -> int:
        if upper_exclusive <= 1:
            return 0
        return (self.next_uint32() * upper_exclusive) >> 32


def format_minor_currency(minor_amount: int, currency_cfg: dict[str, Any]) -> str:
    symbol = str(currency_cfg.get("symbol") or "$")
    exp = int(currency_cfg.get("minor_unit_exponent") if currency_cfg.get("minor_unit_exponent") is not None else 2)
    if exp == 0:
        return f"{symbol}{int(minor_amount):,}"
    divisor = 10**exp
    return f"{symbol}{minor_amount / divisor:,.{exp}f}"


def parse_major_to_minor(raw: str | int | float, minor_unit_exponent: int) -> int:
    """Parse decimal currency string into exact integer minor units (0 decimals for JPY, 2 for USD/EUR/CNY)."""
    s = str(raw).strip().replace(",", "")
    if not s:
        return 0
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    if "." in s:
        whole_s, frac_s = s.split(".", 1)
    else:
        whole_s, frac_s = s, ""
    whole = int(whole_s) if whole_s else 0
    if minor_unit_exponent == 0:
        # Round half up on fractional input if any
        val = whole + (1 if frac_s and frac_s[0] >= "5" else 0)
    else:
        padded = (frac_s + "0" * (minor_unit_exponent + 1))[: minor_unit_exponent + 1]
        frac_val = int(padded[:-1])
        if padded[-1] >= "5":
            frac_val += 1
        val = whole * (10**minor_unit_exponent) + frac_val
    return -val if neg else val


def wilson_95_ci(hits: int, trials: int) -> tuple[float, float]:
    if trials <= 0:
        return 0.0, 0.0
    z = 1.959963984540054
    p = hits / trials
    denom = 1.0 + (z * z) / trials
    center = (p + (z * z) / (2.0 * trials)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * trials)) / trials)) / denom
    return max(0.0, round(center - margin, 5)), min(1.0, round(center + margin, 5))


def _quantile(sorted_vals: list[int], q: float) -> int:
    if not sorted_vals:
        return 0
    # Standard half-up rounding matching TS Math.floor(q * (n - 1) + 0.5)
    idx = int(math.floor((len(sorted_vals) - 1) * q + 0.5))
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return int(sorted_vals[idx])


# ------------------------------------------------------------------
# 1. Snowflakes Calculator
# ------------------------------------------------------------------
def compute_snowflakes(
    catalog: dict[str, Any],
    *,
    tier_counts: dict[int, int],
    total_port_ships: int,
    clan_coal_pct: int = 10,
    clan_steel_pct: int = 10,
    clan_rp_pct: int = 5,
) -> dict[str, Any]:
    sf = catalog["snowflakes"]
    tier_rewards = sf["tier_rewards"]
    clan_opts = sf["clan_bonuses"]

    totals_base = {"coal": 0, "steel": 0, "festive_tokens": 0, "research_points": 0}
    per_tier: list[dict[str, Any]] = []
    eligible_ships = 0

    for tier in range(5, 12):
        cnt = max(0, int(tier_counts.get(tier, 0)))
        eligible_ships += cnt
        rule = tier_rewards.get(str(tier)) or {"resource": "coal", "amount": 0}
        res = str(rule["resource"])
        per_ship = int(rule["amount"])
        sub_base = cnt * per_ship
        if res in totals_base:
            totals_base[res] += sub_base
        per_tier.append(
            {
                "tier": tier,
                "label": "★" if tier == 11 else ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "★"][tier],
                "count": cnt,
                "resource": res,
                "per_ship_base": per_ship,
                "subtotal_base": sub_base,
            }
        )

    def _bonus_tiers(base_val: int, pcts: list[int]) -> list[dict[str, int]]:
        return [{"pct": p, "total": int(round(base_val * (100 + p) / 100.0))} for p in pcts if p > 0]

    coal_selected = int(round(totals_base["coal"] * (100 + clan_coal_pct) / 100.0))
    steel_selected = int(round(totals_base["steel"] * (100 + clan_steel_pct) / 100.0))
    rp_selected = int(round(totals_base["research_points"] * (100 + clan_rp_pct) / 100.0))

    # Fast-clear battles estimate
    fc = sf.get("fast_clear") or {}
    brackets = fc.get("port_size_brackets") or [{"min_ships": 0, "extra_clears": 1}]
    extra_per_battle = 1
    for b in sorted(brackets, key=lambda x: int(x["min_ships"])):
        if total_port_ships >= int(b["min_ships"]):
            extra_per_battle = int(b["extra_clears"])
    clears_per_battle = 1 + extra_per_battle
    est_battles = math.ceil(eligible_ships / clears_per_battle) if eligible_ships > 0 else 0

    tokens = totals_base["festive_tokens"]
    mega_count = tokens // 5
    rem_gift_count = tokens % 5
    token_options = {
        "max_mega": {
            "mega_boxes": mega_count,
            "gift_boxes": rem_gift_count,
            "expected_ships_open_pool": round(mega_count * 0.16 + rem_gift_count * 0.025, 3),
        },
        "all_gift": {
            "gift_boxes": tokens,
            "expected_ships_open_pool": round(tokens * 0.025, 3),
        },
        "all_credits": {
            "credits": tokens * 375_000,
        },
    }

    return {
        "total_port_ships": int(total_port_ships),
        "eligible_tier5_plus": eligible_ships,
        "per_tier": per_tier,
        "resources": {
            "coal": {
                "base": totals_base["coal"],
                "selected_pct": clan_coal_pct,
                "selected_total": coal_selected,
                "bonus_tiers": _bonus_tiers(totals_base["coal"], clan_opts["coal_pct_options"]),
            },
            "steel": {
                "base": totals_base["steel"],
                "selected_pct": clan_steel_pct,
                "selected_total": steel_selected,
                "bonus_tiers": _bonus_tiers(totals_base["steel"], clan_opts["steel_pct_options"]),
            },
            "research_points": {
                "base": totals_base["research_points"],
                "selected_pct": clan_rp_pct,
                "selected_total": rp_selected,
                "bonus_tiers": _bonus_tiers(totals_base["research_points"], clan_opts["rp_pct_options"]),
            },
            "festive_tokens": tokens,
        },
        "fast_clear": {
            "extra_clears_per_1000_bxp": extra_per_battle,
            "clears_per_battle": clears_per_battle,
            "estimated_battles": est_battles,
        },
        "token_redemptions": token_options,
    }


# ------------------------------------------------------------------
# 2. Exact Container Probabilities & Proportional Pool Rollover
# ------------------------------------------------------------------
def _extract_primary_ship_weights_bp(container_cfg: dict[str, Any]) -> dict[str, int]:
    weights = {"common": 0, "uncommon": 0, "rare": 0}
    slot0 = container_cfg["slots"][0]
    for out in slot0["outcomes"]:
        if out.get("type") == "ship_pool":
            pool = str(out["pool"])
            if pool in weights:
                weights[pool] += int(out["weight_bp"])
    return weights


def expected_opens_per_ship(base_prob: float, pity: int, current_pity: int = 0) -> float:
    if base_prob <= 0.0:
        return float(max(1, pity - current_pity))
    m = max(1, pity - max(0, min(pity - 1, current_pity)))
    q = 1.0 - base_prob
    return (1.0 - (q**m)) / base_prob


def compute_effective_pool_rates(
    catalog: dict[str, Any],
    container_id: str,
    remaining_counts: dict[str, int],
) -> dict[str, Any]:
    cfg = catalog["containers"][container_id]
    base_bp = _extract_primary_ship_weights_bp(cfg)
    total_ship_bp = sum(base_bp.values())
    pity = int(cfg["guaranteed_ship_at"])
    p_base = total_ship_bp / 10000.0
    mean_opens = expected_opens_per_ship(p_base, pity, 0)
    eff_total_rate = 1.0 / mean_opens if mean_opens > 0 else 0.0

    active_bp = sum(base_bp[k] for k in POOL_KEYS if int(remaining_counts.get(k, 0)) > 0)
    all_exhausted = active_bp == 0

    pools_out: dict[str, dict[str, Any]] = {}
    for k in POOL_KEYS:
        rem = max(0, int(remaining_counts.get(k, 0)))
        b_rate = base_bp[k] / 10000.0
        if rem > 0 and active_bp > 0:
            eff_rate = (base_bp[k] / active_bp) * p_base
            mult = eff_rate / b_rate if b_rate > 0 else 0.0
            per_ship = eff_rate / rem
        else:
            eff_rate = 0.0
            mult = 0.0
            per_ship = 0.0
        pools_out[k] = {
            "remaining": rem,
            "base_rate": round(b_rate, 6),
            "effective_rate": round(eff_rate, 6),
            "multiplier": round(mult, 4),
            "per_ship_rate": round(per_ship, 6),
            "exhausted": rem == 0,
        }

    return {
        "container_id": container_id,
        "rollover_rule": str(catalog.get("rollover_rule") or "proportional"),
        "base_total_ship_rate": round(p_base, 6),
        "pity_threshold": pity,
        "mean_opens_per_ship": round(mean_opens, 4),
        "long_run_effective_ship_rate": 0.0 if all_exhausted else round(eff_total_rate, 6),
        "compensation_event_rate": round(eff_total_rate, 6) if all_exhausted else 0.0,
        "all_pools_exhausted": all_exhausted,
        "duplicate_compensation": cfg["duplicate_compensation"],
        "pools": pools_out,
    }


# ------------------------------------------------------------------
# 3. Policy Monte Carlo Simulator (Shared PRNG with TypeScript Worker)
# ------------------------------------------------------------------
def _sample_slot_outcome(outcomes: list[dict[str, Any]], rng: Mulberry32) -> dict[str, Any]:
    r = rng.rand_int(10_000)
    acc = 0
    for out in outcomes:
        acc += int(out["weight_bp"])
        if r < acc:
            return out
    return outcomes[-1]


def _pick_pool_proportional(base_bp: dict[str, int], rem_lists: dict[str, list[int]], rng: Mulberry32) -> str | None:
    active_bp = sum(base_bp[k] for k in POOL_KEYS if rem_lists[k])
    if active_bp <= 0:
        return None
    r = rng.rand_int(active_bp)
    acc = 0
    for k in POOL_KEYS:
        if not rem_lists[k]:
            continue
        acc += base_bp[k]
        if r < acc:
            return k
    for k in POOL_KEYS:
        if rem_lists[k]:
            return k
    return None


def simulate_containers(
    catalog: dict[str, Any],
    *,
    owned_ship_ids: set[int],
    wishlist_ship_ids: set[int] | None = None,
    box_counts: dict[str, int],
    pity_counters: dict[str, int] | None = None,
    reinvest_doubloons: bool = False,
    reinvest_container: str = "santas_mega_gift",
    initial_doubloons: int = 0,
    trials: int = 5000,
    seed: int = 20261201,
) -> dict[str, Any]:
    """Run deterministic policy Monte Carlo across Gift / Mega / Ultra + nested Golden Gift."""
    n_trials = max(100, min(MAX_SIM_TRIALS, int(trials)))
    counts = {
        "santas_ultra_gift": max(0, min(MAX_SIM_BOXES, int(box_counts.get("santas_ultra_gift", 0)))),
        "santas_mega_gift": max(0, min(MAX_SIM_BOXES, int(box_counts.get("santas_mega_gift", 0)))),
        "santas_gift": max(0, min(MAX_SIM_BOXES, int(box_counts.get("santas_gift", 0)))),
    }
    base_total_boxes = sum(counts.values())
    if base_total_boxes * n_trials > MAX_SIM_TOTAL_OPENS and base_total_boxes > 0:
        n_trials = max(200, MAX_SIM_TOTAL_OPENS // base_total_boxes)

    wishlist = set(wishlist_ship_ids or set())
    init_pity = pity_counters or {}

    # Prepare immutable starting unowned ship lists per pool in canonical sorted order (Python <-> TS parity)
    santa_pools = catalog["santa_pools"]
    base_unowned: dict[str, list[int]] = {
        k: sorted(int(s["ship_id"]) for s in santa_pools[k] if int(s["ship_id"]) not in owned_ship_ids)
        for k in POOL_KEYS
    }
    golden_cfg = catalog["nested_containers"]["golden_gift"]
    golden_std_base = sorted(
        int(sid) for sid in golden_cfg["ship_groups"]["standard"]["ship_ids"] if int(sid) not in owned_ship_ids
    )
    golden_g_base = sorted(
        int(sid) for sid in golden_cfg["ship_groups"]["golden"]["ship_ids"] if int(sid) not in owned_ship_ids
    )
    golden_pity_limit = int(golden_cfg["guaranteed_ship_at"])
    bf_branch = golden_cfg.get("exhaustion_branch") or {}
    bf_pity_limit = int(bf_branch.get("pity_threshold") or 3)
    bf_comp_steel = int(bf_branch.get("compensation_steel") or 2500)
    bf_ship_id = int(bf_branch.get("ship_id") or 3539941073)
    bf_base_owned = bf_ship_id in owned_ship_ids
    bf_outcomes = (bf_branch.get("slots") or [{}])[0].get("outcomes") or [
        {"type": "bf_ship", "weight_bp": 5000},
        {"type": "resource", "resource": "research_points", "amount": 10000, "weight_bp": 2500},
        {"type": "resource", "resource": "steel", "amount": 5000, "weight_bp": 2500},
    ]

    container_cfgs = catalog["containers"]
    ship_weights_by_box = {cid: _extract_primary_ship_weights_bp(container_cfgs[cid]) for cid in counts}
    pity_limits = {cid: int(container_cfgs[cid]["guaranteed_ship_at"]) for cid in counts}
    comp_steel = {cid: int(container_cfgs[cid]["duplicate_compensation"]["amount"]) for cid in counts}

    reinvest_unit_cost = 1250 if reinvest_container == "santas_mega_gift" else 250
    reinvest_5_cost = 5625 if reinvest_container == "santas_mega_gift" else 1125
    reinvest_20_cost = 18750 if reinvest_container == "santas_mega_gift" else 4500
    init_dubs = max(0, int(initial_doubloons)) if reinvest_doubloons else 0

    # Metrics arrays
    total_ships_arr: list[int] = []
    total_all_ships_arr: list[int] = []
    rare_ships_arr: list[int] = []
    uncommon_ships_arr: list[int] = []
    common_ships_arr: list[int] = []
    golden_boxes_arr: list[int] = []
    golden_ships_arr: list[int] = []
    bf_boxes_arr: list[int] = []
    bf_ships_arr: list[int] = []
    dup_santa_ships_arr: list[int] = []
    dubs_arr: list[int] = []
    dubs_gross_arr: list[int] = []
    dubs_spent_arr: list[int] = []
    coal_arr: list[int] = []
    steel_arr: list[int] = []
    dup_steel_arr: list[int] = []
    rp_arr: list[int] = []
    credits_arr: list[int] = []
    prem_days_arr: list[int] = []
    reinvested_boxes_arr: list[int] = []

    santa_cleared_hits = 0
    golden_cleared_hits = 0
    bf_owned_hits = 0
    wishlist_any_hits = 0
    wishlist_all_hits = 0
    unowned_wishlist = wishlist - owned_ship_ids

    rng = Mulberry32(seed)

    # Opening order: Ultra -> Mega -> Gift (highest rare share first when pools shrink)
    open_order = ("santas_ultra_gift", "santas_mega_gift", "santas_gift")

    for _ in range(n_trials):
        rem = {k: list(base_unowned[k]) for k in POOL_KEYS}
        g_std = list(golden_std_base)
        g_gold = list(golden_g_base)
        bf_owned = bf_base_owned

        pity = {
            cid: max(0, min(pity_limits[cid] - 1, int(init_pity.get(cid, 0))))
            for cid in counts
        }
        g_pity = max(0, min(golden_pity_limit - 1, int(init_pity.get("golden_gift", 0))))
        bf_pity = max(0, min(bf_pity_limit - 1, int(init_pity.get("battle_forged", 0))))

        got_ships = 0
        got_rare = 0
        got_uncommon = 0
        got_common = 0
        got_g_boxes = 0
        got_g_ships = 0
        got_bf_boxes = 0
        got_bf_ships = 0
        got_dup_santa_ships = 0
        got_dubs = 0
        spendable_dubs = init_dubs
        dubs_reinvest_spent = 0
        got_coal = 0
        got_steel = 0
        got_dup_steel = 0
        got_rp = 0
        got_credits = 0
        got_prem = 0
        reinvested = 0
        acquired_ids: set[int] = set()

        queue = dict(counts)
        max_extra_reinvest = 500

        def _open_battle_forged(acquired_ids: set[int] = acquired_ids) -> None:
            nonlocal bf_pity, bf_owned, got_bf_boxes, got_bf_ships, got_steel, got_dup_steel, got_rp
            got_bf_boxes += 1
            forced_bf = bf_pity >= bf_pity_limit - 1
            if forced_bf:
                hit_bf = True
            else:
                bout = _sample_slot_outcome(bf_outcomes, rng)
                if bout["type"] == "bf_ship":
                    hit_bf = True
                else:
                    hit_bf = False
                    bf_pity += 1
                    if bout["type"] == "resource":
                        rname = bout["resource"]
                        if rname == "steel":
                            got_steel += int(bout["amount"])
                        elif rname == "research_points":
                            got_rp += int(bout["amount"])
            if hit_bf:
                bf_pity = 0
                if not bf_owned:
                    bf_owned = True
                    acquired_ids.add(bf_ship_id)
                    got_bf_ships += 1
                else:
                    got_steel += bf_comp_steel
                    got_dup_steel += bf_comp_steel

        def _open_golden(
            g_std: list[int] = g_std,
            g_gold: list[int] = g_gold,
            acquired_ids: set[int] = acquired_ids,
        ) -> None:
            nonlocal g_pity, got_g_ships, got_steel, got_rp
            # Golden Gift always retains its 10-open pity; when all Golden ships are owned,
            # a ship roll awards a separate Battle Forged container!
            forced = g_pity >= golden_pity_limit - 1
            if forced:
                hit_ship = True
            else:
                out = _sample_slot_outcome(golden_cfg["slots"][0]["outcomes"], rng)
                if out["type"] == "nested_ship_group":
                    hit_ship = True
                else:
                    hit_ship = False
                    g_pity += 1
                    if out["type"] == "resource":
                        rname = out["resource"]
                        if rname == "steel":
                            got_steel += int(out["amount"])
                        elif rname == "research_points":
                            got_rp += int(out["amount"])

            if hit_ship:
                g_pity = 0
                if not g_std and not g_gold:
                    _open_battle_forged()
                    return
                if g_std and g_gold:
                    # 99.99% standard vs 0.01% golden variant per live Vortex weights
                    pool_ref = g_gold if rng.rand_int(10_000) < 1 else g_std
                elif g_std:
                    pool_ref = g_std
                else:
                    pool_ref = g_gold
                idx = rng.rand_int(len(pool_ref))
                sid = pool_ref.pop(idx)
                acquired_ids.add(sid)
                got_g_ships += 1

        while True:
            opened_any = False
            for cid in open_order:
                n_open = queue[cid]
                if n_open <= 0:
                    continue
                queue[cid] = 0
                opened_any = True
                cfg = container_cfgs[cid]
                slot0_outcomes = cfg["slots"][0]["outcomes"]
                side_slots = cfg["slots"][1:]
                c_weights = ship_weights_by_box[cid]
                c_pity_limit = pity_limits[cid]
                c_comp = comp_steel[cid]

                for _box_i in range(n_open):
                    # Slot 0 (Primary): mutually exclusive between ship drop, Golden Gift, and Slot-0 resources
                    forced_ship = pity[cid] >= c_pity_limit - 1
                    if forced_ship:
                        pity[cid] = 0
                        picked_pool = _pick_pool_proportional(c_weights, rem, rng)
                        if picked_pool is None:
                            got_steel += c_comp
                            got_dup_steel += c_comp
                            got_dup_santa_ships += 1
                        else:
                            pool_list = rem[picked_pool]
                            sid = pool_list.pop(rng.rand_int(len(pool_list)))
                            acquired_ids.add(sid)
                            got_ships += 1
                            if picked_pool == "rare":
                                got_rare += 1
                            elif picked_pool == "uncommon":
                                got_uncommon += 1
                            else:
                                got_common += 1
                    else:
                        out0 = _sample_slot_outcome(slot0_outcomes, rng)
                        otype = out0["type"]
                        if otype == "ship_pool":
                            pity[cid] = 0
                            picked_pool = _pick_pool_proportional(c_weights, rem, rng)
                            if picked_pool is None:
                                got_steel += c_comp
                                got_dup_steel += c_comp
                                got_dup_santa_ships += 1
                            else:
                                pool_list = rem[picked_pool]
                                sid = pool_list.pop(rng.rand_int(len(pool_list)))
                                acquired_ids.add(sid)
                                got_ships += 1
                                if picked_pool == "rare":
                                    got_rare += 1
                                elif picked_pool == "uncommon":
                                    got_uncommon += 1
                                else:
                                    got_common += 1
                        else:
                            pity[cid] += 1
                            if otype == "container" and out0.get("container_id") == "golden_gift":
                                got_g_boxes += 1
                                _open_golden()
                            elif otype == "resource":
                                rname = out0["resource"]
                                amt = int(out0["amount"])
                                if rname == "doubloons":
                                    got_dubs += amt
                                    spendable_dubs += amt
                                elif rname == "coal":
                                    got_coal += amt
                                elif rname == "steel":
                                    got_steel += amt
                                elif rname == "credits":
                                    got_credits += amt
                                elif rname == "premium_days":
                                    got_prem += amt

                    # Independent side slots (Ultra Slots 1 & 2) always resolve even on forced Slot 0 pity
                    for side in side_slots:
                        sout = _sample_slot_outcome(side["outcomes"], rng)
                        if sout["type"] == "resource":
                            rname = sout["resource"]
                            amt = int(sout["amount"])
                            if rname == "doubloons":
                                got_dubs += amt
                                spendable_dubs += amt
                            elif rname == "coal":
                                got_coal += amt
                            elif rname == "steel":
                                got_steel += amt
                            elif rname == "credits":
                                got_credits += amt
                            elif rname == "premium_days":
                                got_prem += amt

            if reinvest_doubloons and reinvest_container in queue and reinvested < max_extra_reinvest:
                if spendable_dubs >= reinvest_20_cost and reinvested + 20 <= max_extra_reinvest:
                    spendable_dubs -= reinvest_20_cost
                    dubs_reinvest_spent += reinvest_20_cost
                    queue[reinvest_container] += 20
                    reinvested += 20
                    continue
                if spendable_dubs >= reinvest_5_cost and reinvested + 5 <= max_extra_reinvest:
                    spendable_dubs -= reinvest_5_cost
                    dubs_reinvest_spent += reinvest_5_cost
                    queue[reinvest_container] += 5
                    reinvested += 5
                    continue
                if spendable_dubs >= reinvest_unit_cost:
                    buy_n = min(spendable_dubs // reinvest_unit_cost, max_extra_reinvest - reinvested)
                    if buy_n > 0:
                        cost_u = buy_n * reinvest_unit_cost
                        spendable_dubs -= cost_u
                        dubs_reinvest_spent += cost_u
                        queue[reinvest_container] += buy_n
                        reinvested += buy_n
                        continue

            if not opened_any:
                break

        total_ships_arr.append(got_ships)
        total_all_ships_arr.append(got_ships + got_g_ships + got_bf_ships)
        rare_ships_arr.append(got_rare)
        uncommon_ships_arr.append(got_uncommon)
        common_ships_arr.append(got_common)
        golden_boxes_arr.append(got_g_boxes)
        golden_ships_arr.append(got_g_ships)
        bf_boxes_arr.append(got_bf_boxes)
        bf_ships_arr.append(got_bf_ships)
        dup_santa_ships_arr.append(got_dup_santa_ships)
        dubs_arr.append(spendable_dubs if reinvest_doubloons else got_dubs)
        dubs_gross_arr.append(got_dubs)
        dubs_spent_arr.append(dubs_reinvest_spent)
        coal_arr.append(got_coal)
        steel_arr.append(got_steel)
        dup_steel_arr.append(got_dup_steel)
        rp_arr.append(got_rp)
        credits_arr.append(got_credits)
        prem_days_arr.append(got_prem)
        reinvested_boxes_arr.append(reinvested)

        if not rem["common"] and not rem["uncommon"] and not rem["rare"]:
            santa_cleared_hits += 1
        if not g_std and not g_gold:
            golden_cleared_hits += 1
        if bf_owned:
            bf_owned_hits += 1

        if unowned_wishlist:
            hit_w = len(unowned_wishlist & acquired_ids)
            if hit_w >= 1:
                wishlist_any_hits += 1
            if hit_w == len(unowned_wishlist):
                wishlist_all_hits += 1

    def _stats(arr: list[int]) -> dict[str, Any]:
        s = sorted(arr)
        return {
            "mean": round(sum(s) / len(s), 3) if s else 0.0,
            "p10": _quantile(s, 0.10),
            "p50": _quantile(s, 0.50),
            "p90": _quantile(s, 0.90),
        }

    any_lo, any_hi = wilson_95_ci(wishlist_any_hits, n_trials)
    all_lo, all_hi = wilson_95_ci(wishlist_all_hits, n_trials)

    return {
        "trials": n_trials,
        "seed": seed,
        "season_id": catalog["season_id"],
        "box_counts": counts,
        "reinvest_doubloons": reinvest_doubloons,
        "initial_doubloons": init_dubs,
        "summary": {
            "total_ships": _stats(total_ships_arr),
            "total_all_ships": _stats(total_all_ships_arr),
            "rare_ships": _stats(rare_ships_arr),
            "uncommon_ships": _stats(uncommon_ships_arr),
            "common_ships": _stats(common_ships_arr),
            "golden_gifts": _stats(golden_boxes_arr),
            "golden_ships": _stats(golden_ships_arr),
            "battle_forged_opened": _stats(bf_boxes_arr),
            "battle_forged_ships": _stats(bf_ships_arr),
            "duplicate_santa_ships": _stats(dup_santa_ships_arr),
            "doubloons": _stats(dubs_arr),
            "doubloons_gross": _stats(dubs_gross_arr),
            "doubloons_spent": _stats(dubs_spent_arr),
            "coal": _stats(coal_arr),
            "steel": _stats(steel_arr),
            "steel_from_duplicates": _stats(dup_steel_arr),
            "research_points": _stats(rp_arr),
            "credits": _stats(credits_arr),
            "premium_days": _stats(prem_days_arr),
            "reinvested_boxes": _stats(reinvested_boxes_arr),
        },
        "pool_completion": {
            "santa_cleared_prob": round(santa_cleared_hits / n_trials, 5),
            "golden_cleared_prob": round(golden_cleared_hits / n_trials, 5),
            "bf_owned_prob": round(bf_owned_hits / n_trials, 5),
        },
        "wishlist": {
            "unowned_target_count": len(unowned_wishlist),
            "prob_at_least_one": round(wishlist_any_hits / n_trials, 5) if unowned_wishlist else 0.0,
            "prob_at_least_one_ci95": [any_lo, any_hi] if unowned_wishlist else [0.0, 0.0],
            "prob_all": round(wishlist_all_hits / n_trials, 5) if unowned_wishlist else 0.0,
            "prob_all_ci95": [all_lo, all_hi] if unowned_wishlist else [0.0, 0.0],
        },
    }


# ------------------------------------------------------------------
# 4. Exact Marginal Cost-to-Go & Unified Acquisition Optimizer
# ------------------------------------------------------------------
def exact_expected_crate_dubs_for_target(
    *,
    weights_bp: tuple[int, int, int],  # (common, uncommon, rare)
    pity_limit: int,
    unit_dub_cost: float,
    counts: tuple[int, int, int],
    target_pool_idx: int | None,  # None = clear ALL remaining ships; 2 = hit any rare ship
    current_pity: int = 0,
) -> float:
    """Exact DP cost-to-go J(n, k) in marginal Doubloons at ship-event boundaries."""
    total_bp = sum(weights_bp)
    p_base = total_bp / 10000.0
    cost_fresh = unit_dub_cost * expected_opens_per_ship(p_base, pity_limit, 0)
    cost_first = unit_dub_cost * expected_opens_per_ship(p_base, pity_limit, current_pity)

    if target_pool_idx is None:
        total_rem = sum(counts)
        if total_rem <= 0:
            return 0.0
        return cost_first + max(0, total_rem - 1) * cost_fresh

    # Target: obtain at least one ship from target_pool_idx (e.g. rare=2)
    if counts[target_pool_idx] <= 0:
        return 0.0

    # Clamp state space safely
    n0, n1, n2 = counts
    if (n0 + 1) * (n1 + 1) * (n2 + 1) > MAX_DP_STATES:
        # Analytic proportional approximation when huge
        active = sum(weights_bp[i] for i in range(3) if counts[i] > 0)
        p_t = weights_bp[target_pool_idx] / active if active > 0 else 1.0
        return cost_first + max(0.0, (1.0 / p_t) - 1.0) * cost_fresh

    @lru_cache(maxsize=MAX_DP_STATES)
    def _dp(c0: int, c1: int, c2: int, is_first: bool) -> float:
        rem_tuple = (c0, c1, c2)
        if rem_tuple[target_pool_idx] <= 0:
            return 0.0
        active = (
            (weights_bp[0] if c0 > 0 else 0)
            + (weights_bp[1] if c1 > 0 else 0)
            + (weights_bp[2] if c2 > 0 else 0)
        )
        if active <= 0:
            return 0.0
        step_cost = cost_first if is_first else cost_fresh
        exp_future = 0.0
        if c0 > 0 and target_pool_idx != 0:
            exp_future += (weights_bp[0] / active) * _dp(c0 - 1, c1, c2, False)
        if c1 > 0 and target_pool_idx != 1:
            exp_future += (weights_bp[1] / active) * _dp(c0, c1 - 1, c2, False)
        if c2 > 0 and target_pool_idx != 2:
            exp_future += (weights_bp[2] / active) * _dp(c0, c1, c2 - 1, False)
        return step_cost + exp_future

    return _dp(n0, n1, n2, True)


def _expected_ships_from_fixed_opens(
    n_opens: int,
    *,
    base_prob: float,
    pity_limit: int,
    start_pity: int,
    max_ships: int,
) -> float:
    """Exact finite-horizon expected ship count for opening `n_opens` crates from `start_pity`, capped by `max_ships`."""
    if n_opens <= 0 or max_ships <= 0:
        return 0.0
    p0 = max(0, min(pity_limit - 1, int(start_pity)))
    # State distribution over (pity_counter) for up to max_ships (exact DP over ships won)
    # Track expected ships via DP over (remaining_opens, pity, ships_left) when small, else state-dist Markov chain
    cap_ships = min(max_ships, n_opens)
    # Distribution dict: (pity, ships_won) -> prob (compact because pity < pity_limit <= 100 and ships_won <= cap_ships)
    dist: dict[tuple[int, int], float] = {(p0, 0): 1.0}
    for _ in range(n_opens):
        nxt: dict[tuple[int, int], float] = {}
        for (k, won), prob in dist.items():
            if prob < 1e-12:
                continue
            if won >= cap_ships:
                nxt[(0, cap_ships)] = nxt.get((0, cap_ships), 0.0) + prob
                continue
            p_hit = 1.0 if k >= pity_limit - 1 else base_prob
            if p_hit > 0.0:
                nxt[(0, won + 1)] = nxt.get((0, won + 1), 0.0) + prob * p_hit
            if p_hit < 1.0:
                nxt[(k + 1, won)] = nxt.get((k + 1, won), 0.0) + prob * (1.0 - p_hit)
        dist = nxt
    return sum(won * prob for (_, won), prob in dist.items())


def optimal_token_allocation(
    *,
    tokens: int,
    gift_pity: int = 0,
    mega_pity: int = 0,
    gift_pity_limit: int = 100,
    mega_pity_limit: int = 15,
    remaining_ships: int = 10,
) -> dict[str, Any]:
    """Exact fixed-allocation search for Festive Tokens, reporting exact EV of the displayed plan."""
    t_cap = max(0, min(500, int(tokens)))
    rem_ships = max(0, int(remaining_ships))
    if t_cap == 0 or rem_ships <= 0:
        return {
            "mega_boxes": 0,
            "gift_boxes": 0,
            "open_gift_first": 0,
            "tokens_spent": 0,
            "expected_ships": 0.0,
            "reason": "no_tokens_or_ships",
        }

    gp = max(0, min(gift_pity_limit - 1, int(gift_pity)))
    mp = max(0, min(mega_pity_limit - 1, int(mega_pity)))
    gift_to_pity = gift_pity_limit - gp

    def _fixed_plan_ev(n_megas: int, n_gifts: int) -> float:
        # Exact joint expectation of opening n_gifts (from gp) + n_megas (from mp) capped by rem_ships
        cap_s = min(rem_ships, n_megas + n_gifts)
        # First compute distribution of ships won from gifts
        g_dist: dict[tuple[int, int], float] = {(gp, 0): 1.0}
        for _ in range(n_gifts):
            nxt: dict[tuple[int, int], float] = {}
            for (k, w), pr in g_dist.items():
                if pr < 1e-12:
                    continue
                if w >= cap_s:
                    nxt[(0, cap_s)] = nxt.get((0, cap_s), 0.0) + pr
                    continue
                p_h = 1.0 if k >= gift_pity_limit - 1 else 0.025
                if p_h > 0.0:
                    nxt[(0, w + 1)] = nxt.get((0, w + 1), 0.0) + pr * p_h
                if p_h < 1.0:
                    nxt[(k + 1, w)] = nxt.get((k + 1, w), 0.0) + pr * (1.0 - p_h)
            g_dist = nxt
        # Collapse gift pity -> distribution over ships_won after gifts
        after_g: dict[int, float] = {}
        for (_, w), pr in g_dist.items():
            after_g[w] = after_g.get(w, 0.0) + pr
        # Then open n_megas from mp
        m_dist: dict[tuple[int, int], float] = {(mp, w): pr for w, pr in after_g.items()}
        for _ in range(n_megas):
            nxt = {}
            for (k, w), pr in m_dist.items():
                if pr < 1e-12:
                    continue
                if w >= cap_s:
                    nxt[(0, cap_s)] = nxt.get((0, cap_s), 0.0) + pr
                    continue
                p_h = 1.0 if k >= mega_pity_limit - 1 else 0.16
                if p_h > 0.0:
                    nxt[(0, w + 1)] = nxt.get((0, w + 1), 0.0) + pr * p_h
                if p_h < 1.0:
                    nxt[(k + 1, w)] = nxt.get((k + 1, w), 0.0) + pr * (1.0 - p_h)
            m_dist = nxt
        return sum(w * pr for (_, w), pr in m_dist.items())

    # Evaluate all feasible fixed allocations (megas, gifts) spending all t_cap tokens:
    # candidate megas in 0..(t_cap // 5) with gifts = t_cap - 5 * megas
    best_ev = -1.0
    best_megas = t_cap // 5
    best_gifts = t_cap % 5
    max_megas = t_cap // 5
    # Always evaluate max-mega, and if gift_to_pity <= t_cap also evaluate spending gifts to trigger gift pity!
    candidates: set[tuple[int, int]] = {(max_megas, t_cap - max_megas * 5)}
    if gift_to_pity <= t_cap:
        rem_t = t_cap - gift_to_pity
        m_after = rem_t // 5
        candidates.add((m_after, gift_to_pity + (rem_t % 5)))
    if t_cap <= 80:
        for m in range(0, max_megas + 1):
            candidates.add((m, t_cap - m * 5))

    for m, g in sorted(candidates):
        ev = _fixed_plan_ev(m, g)
        if ev > best_ev + 1e-12:
            best_ev = ev
            best_megas = m
            best_gifts = g

    hit_gift_pity_first = best_megas < max_megas and gift_to_pity <= best_gifts
    return {
        "mega_boxes": best_megas,
        "gift_boxes": best_gifts,
        "open_gift_first": gift_to_pity if hit_gift_pity_first else 0,
        "tokens_spent": best_megas * 5 + best_gifts,
        "expected_ships": round(min(float(rem_ships), best_ev), 6),
        "reason": "gift_pity_imminent" if hit_gift_pity_first else "mega_dominates_per_token",
    }


def optimize_acquisition(
    catalog: dict[str, Any],
    *,
    owned_ship_ids: set[int],
    wishlist_ship_ids: set[int] | None = None,
    sold_tech_tree_ships: list[dict[str, Any]] | None = None,
    wallet: dict[str, Any],
    currency: str = "USD",
    custom_prices_minor: dict[str, int] | None = None,
    pity_counters: dict[str, int] | None = None,
    goal: str = "max_ships",  # "max_ships" | "snipe_wishlist" | "clear_pool"
    payment_path: str = "real_money",  # "doubloons" | "real_money"
    birthday_coupon_mode: str = "none",  # "none" | "doubloon_topup" | "cash_bundle"
    birthday_topup_dubs: int = 75_000,
    starting_dub_valuation: str = "standard",  # "sunk" | "birthday" | "standard"
    allow_steel_scrub: bool = False,
    allow_steel_to_coal: bool = False,
    steel_reserve_goal: int = 0,
    include_rb_reset_advice: bool = False,
    rb_has_double_bonus: bool = True,
    researched_unbought_t10_count: int = 0,
) -> dict[str, Any]:
    """Produce a systematic, auditable step-by-step ship acquisition plan."""
    cur_code = currency if currency in catalog["currencies"] else "USD"
    cur_cfg = catalog["currencies"][cur_code]
    cur_exp = int(cur_cfg["minor_unit_exponent"])
    ref_pack = cur_cfg["reference_doubloon_pack"]
    ref_minor_per_dub = ref_pack["price_minor"] / max(1, int(ref_pack["doubloons"]))
    overrides = custom_prices_minor or {}

    bday_cfg = catalog["birthday_coupon"]
    bday_max_bonus = int(bday_cfg.get("max_bonus_doubloons") or 75_000)

    # Wallet inputs (integers)
    cash_budget_minor = max(0, int(wallet.get("cash_budget_minor") or 0))
    if payment_path == "doubloons":
        cash_budget_minor = 0
    dubs = max(0, int(wallet.get("doubloons") or 0))
    coal = max(0, int(wallet.get("coal") or 0))
    steel = max(0, int(wallet.get("steel") or 0))
    credits_bal = max(0, int(wallet.get("credits") or 0))
    free_xp = max(0, int(wallet.get("free_xp") or 0))
    research_points = max(0, int(wallet.get("research_points") or 0))
    community_tokens = max(0, int(wallet.get("community_tokens") or 0))
    festive_tokens = max(0, int(wallet.get("festive_tokens") or 0))
    has_res_coupon = bool(wallet.get("has_resource_coupon_25", True))
    has_dub_coupon = bool(wallet.get("has_doubloon_coupon_25", True))

    pity = pity_counters or {}
    wishlist = set(wishlist_ship_ids or set())
    fallback_ships = catalog.get("fallback_ships") or {}

    # Track mutable working copy of owned set across recommended steps
    working_owned = set(owned_ship_ids)
    santa_pools = catalog["santa_pools"]

    def _pool_remaining_counts(owned_set: set[int]) -> dict[str, int]:
        return {
            k: sum(1 for s in santa_pools[k] if int(s["ship_id"]) not in owned_set)
            for k in POOL_KEYS
        }

    before_counts = _pool_remaining_counts(working_owned)
    before_rates_mega = compute_effective_pool_rates(catalog, "santas_mega_gift", before_counts)
    before_rates_ultra = compute_effective_pool_rates(catalog, "santas_ultra_gift", before_counts)

    # Marginal Doubloon cost per Mega 20-pack opening (always marginal Dubs, never distorted by sunk fiat!)
    mega_unit_dub = 18750.0 / 20.0  # 937.5 Dubs/Mega
    mega_weights_bp = _extract_primary_ship_weights_bp(catalog["containers"]["santas_mega_gift"])
    mega_weights_tuple = (mega_weights_bp["common"], mega_weights_bp["uncommon"], mega_weights_bp["rare"])
    mega_pity_limit = int(catalog["containers"]["santas_mega_gift"]["guaranteed_ship_at"])
    mega_pity_now = max(0, min(mega_pity_limit - 1, int(pity.get("santas_mega_gift", 0))))

    # Expected marginal Doubloons per ship drop (gross & net of ~125 Dub/box slot-0 rebate)
    mega_mean_opens = expected_opens_per_ship(sum(mega_weights_tuple) / 10000.0, mega_pity_limit, 0)
    gross_dubs_per_ship = mega_unit_dub * mega_mean_opens  # ~5430.8 Dubs
    net_dubs_per_ship = (mega_unit_dub - 125.0) * mega_mean_opens  # ~4706.7 Dubs

    # Determine target pool index dynamically from actual unowned wishlist IDs (not hardcoded rare=2!)
    def _unowned_wishlist_by_pool(owned_set: set[int]) -> dict[str, set[int]]:
        out: dict[str, set[int]] = {k: set() for k in POOL_KEYS}
        for k in POOL_KEYS:
            for e in santa_pools[k]:
                sid = int(e["ship_id"])
                if sid in wishlist and sid not in owned_set:
                    out[k].add(sid)
        return out

    def _marginal_dub_value(pool_key: str, owned_set: set[int]) -> float:
        rem = _pool_remaining_counts(owned_set)
        tup = (rem["common"], rem["uncommon"], rem["rare"])
        p_idx = POOL_KEYS.index(pool_key)
        if tup[p_idx] <= 0:
            return 0.0
        if goal == "snipe_wishlist":
            wl_map = _unowned_wishlist_by_pool(owned_set)
            wl_pools = [i for i, k in enumerate(POOL_KEYS) if wl_map[k]]
            if not wl_pools:
                return 0.0
            # Expected cost to hit any pool containing an unowned wishlist ship
            t_idx = wl_pools[-1]
        else:
            t_idx = None
        base_j = exact_expected_crate_dubs_for_target(
            weights_bp=mega_weights_tuple,
            pity_limit=mega_pity_limit,
            unit_dub_cost=mega_unit_dub,
            counts=tup,
            target_pool_idx=t_idx,
            current_pity=mega_pity_now,
        )
        next_tup = list(tup)
        next_tup[p_idx] -= 1
        after_j = exact_expected_crate_dubs_for_target(
            weights_bp=mega_weights_tuple,
            pity_limit=mega_pity_limit,
            unit_dub_cost=mega_unit_dub,
            counts=(next_tup[0], next_tup[1], next_tup[2]),
            target_pool_idx=t_idx,
            current_pity=mega_pity_now,
        )
        val = max(0.0, base_j - after_j)
        if t_idx is None:
            # Finite-horizon first-ship cost from current pity when pool is small
            first_ship_cost = mega_unit_dub * expected_opens_per_ship(
                sum(mega_weights_tuple) / 10000.0, mega_pity_limit, mega_pity_now
            )
            return min(val, first_ship_cost) if sum(tup) == 1 else max(val, net_dubs_per_ship)
        return val

    steps: list[dict[str, Any]] = []
    dubs_saved_vs_blind = 0.0
    scrubbed_ship_ids: list[int] = []

    # ------------------------------------------------------------------
    # STEP 1: Tech-Tree Credit Re-Buys, Free XP & Claim-Before-Reset RB
    # ------------------------------------------------------------------
    step1_actions: list[dict[str, Any]] = []
    est_credits_spent = 0
    extra_tokens_from_tt = 0
    extra_coal_from_tt = 0
    extra_steel_from_tt = 0
    tier_costs = catalog["tech_tree_estimates"]["tier_credit_costs"]
    sf_rewards = catalog["snowflakes"]["tier_rewards"]

    seen_tt_ids: set[int] = set()
    for ship in sold_tech_tree_ships or []:
        sid = int(ship.get("ship_id") or 0)
        if sid <= 0 or sid in seen_tt_ids:
            continue
        seen_tt_ids.add(sid)
        tier = int(ship.get("tier") or 0)
        if not (5 <= tier <= 10):
            continue
        cost_cr = int(tier_costs.get(str(tier), 0))
        if credits_bal - est_credits_spent >= cost_cr and cost_cr > 0:
            rew = sf_rewards[str(tier)]
            est_credits_spent += cost_cr
            if rew["resource"] == "festive_tokens":
                extra_tokens_from_tt += int(rew["amount"])
            elif rew["resource"] == "coal":
                extra_coal_from_tt += int(rew["amount"])
            elif rew["resource"] == "steel":
                extra_steel_from_tt += int(rew["amount"])
            step1_actions.append(
                {
                    "kind": "tech_tree_rebuy",
                    "ship_id": sid,
                    "name_en": ship.get("name_en") or f"Ship-{sid}",
                    "name_zh": ship.get("name_zh") or ship.get("name_en") or f"Ship-{sid}",
                    "tier": tier,
                    "credit_cost": cost_cr,
                    "reward_resource": rew["resource"],
                    "reward_amount": int(rew["amount"]),
                }
            )

    if researched_unbought_t10_count > 0:
        t10_cost = int(tier_costs["10"])
        affordable_t10 = min(researched_unbought_t10_count, max(0, (credits_bal - est_credits_spent) // t10_cost))
        if affordable_t10 > 0:
            est_credits_spent += affordable_t10 * t10_cost
            extra_tokens_from_tt += affordable_t10
            step1_actions.append(
                {
                    "kind": "researched_t10_buy",
                    "count": affordable_t10,
                    "credit_cost": affordable_t10 * t10_cost,
                    "reward_resource": "festive_tokens",
                    "reward_amount": affordable_t10,
                }
            )

    rb_note: dict[str, Any] | None = None
    if include_rb_reset_advice:
        haru = catalog["tech_tree_estimates"]["rb_reset_presets"]["harugumo_line"]
        rp_gain = int(haru["double_bonus_rp"] if rb_has_double_bonus else haru["base_rp"])
        can_afford_fxp = free_xp >= int(haru["fxp_cost"])
        can_afford_cr = (credits_bal - est_credits_spent) >= int(haru["credit_cost_repurchase"])
        rb_note = {
            "preset": "harugumo_line",
            "fxp_cost": int(haru["fxp_cost"]),
            "credit_cost_repurchase": int(haru["credit_cost_repurchase"]),
            "rp_gain": rp_gain,
            "affordable": can_afford_fxp and can_afford_cr,
            "claim_before_reset_required": True,
            "warning_en": "Claim ALL pending Snowflakes on affected ships BEFORE resetting the line—resetting sells ships and rebuying never grants a second Snowflake.",
            "warning_zh": "重置研发线前务必先扫完该线路所有战舰的圣诞雪花！重置会出售战舰，且重新购买不会重复获得雪花。",
        }

    coal_working = coal + extra_coal_from_tt
    steel_working = steel + extra_steel_from_tt
    tokens_working = festive_tokens + extra_tokens_from_tt
    credits_working = credits_bal - est_credits_spent

    steps.append(
        {
            "step": 1,
            "id": "tech_tree_snowflakes",
            "title_en": "Tech-Tree Credit Snowflakes & Free XP / RB Sequencing",
            "title_zh": "第一步：银币线扫雪与全局经验/研发局时序",
            "actions": step1_actions,
            "rb_reset_guidance": rb_note,
            "summary": {
                "credits_spent": est_credits_spent,
                "extra_coal": extra_coal_from_tt,
                "extra_steel": extra_steel_from_tt,
                "extra_festive_tokens": extra_tokens_from_tt,
            },
        }
    )

    # ------------------------------------------------------------------
    # STEP 2: Non-Premium Resource Scrubbing (Coal + 25% Resource Coupon + Optional Steel->Coal + CT)
    # ------------------------------------------------------------------
    steel_convertible = max(0, steel_working - max(0, steel_reserve_goal))
    steel_converted = 0
    coal_candidates: list[dict[str, Any]] = []

    for pkey in POOL_KEYS:
        for entry in santa_pools[pkey]:
            sid = int(entry["ship_id"])
            if sid in working_owned:
                continue
            coal_price = entry.get("armory_coal")
            if coal_price is not None:
                v_dub = _marginal_dub_value(pkey, working_owned)
                score_per_1k = (1000.0 * v_dub) / max(1, int(coal_price))
                meta = fallback_ships.get(str(sid)) or {}
                coal_candidates.append(
                    {
                        "ship_id": sid,
                        "pool": pkey,
                        "name_en": meta.get("name_en") or f"Ship-{sid}",
                        "name_zh": meta.get("name_zh") or meta.get("name_en") or f"Ship-{sid}",
                        "tier": int(meta.get("tier") or 0),
                        "coal_base": int(coal_price),
                        "resource_coupon_eligible": bool(entry.get("resource_coupon_eligible")),
                        "marginal_dub_value": round(v_dub, 1),
                        "dubs_per_1k_coal": round(score_per_1k, 2),
                        "is_wishlist": sid in wishlist,
                    }
                )

    coal_candidates.sort(key=lambda x: (-x["dubs_per_1k_coal"], x["coal_base"]))

    def _simulate_coal_plan(coupon_sid: int | None) -> tuple[list[dict[str, Any]], int, int, int, int, bool]:
        c_bal = coal_working
        s_bal = steel_working
        s_conv_avail = steel_convertible
        s_conv_used = 0
        c_spent_local = 0
        used_cp = False
        chosen: list[dict[str, Any]] = []
        ordered = sorted(
            coal_candidates,
            key=lambda x: (
                int(round(x["coal_base"] * 0.75)) if (coupon_sid is not None and x["ship_id"] == coupon_sid) else x["coal_base"],
                -x["dubs_per_1k_coal"],
            ),
        )
        for cand in ordered:
            use_cp = has_res_coupon and not used_cp and coupon_sid is not None and cand["ship_id"] == coupon_sid
            eff_c = int(round(cand["coal_base"] * 0.75)) if use_cp else cand["coal_base"]
            if c_bal >= eff_c:
                c_bal -= eff_c
                c_spent_local += eff_c
            elif allow_steel_to_coal and (c_bal + s_conv_avail * 10) >= eff_c:
                shortfall = eff_c - c_bal
                need_steel = math.ceil(shortfall / 10.0)
                if need_steel <= s_conv_avail:
                    # 1 Steel -> 10 Coal; keep surplus Coal!
                    c_bal = c_bal + need_steel * 10 - eff_c
                    c_spent_local += eff_c
                    s_bal -= need_steel
                    s_conv_avail -= need_steel
                    s_conv_used += need_steel
                else:
                    continue
            else:
                continue
            if use_cp:
                used_cp = True
            chosen.append(
                {
                    "kind": "buy_coal_ship",
                    **cand,
                    "coal_cost_final": eff_c,
                    "used_resource_coupon_25": use_cp,
                }
            )
        return chosen, c_bal, s_bal, c_spent_local, s_conv_used, used_cp

    coupon_options: list[int | None] = [None]
    if has_res_coupon:
        coupon_options.extend(c["ship_id"] for c in coal_candidates if c["resource_coupon_eligible"])

    best_plan_tuple = _simulate_coal_plan(None)
    for opt_sid in coupon_options[1:]:
        trial = _simulate_coal_plan(opt_sid)
        cur_score = (len(trial[0]), sum(a["marginal_dub_value"] for a in trial[0]), trial[1], -trial[4])
        best_score = (
            len(best_plan_tuple[0]),
            sum(a["marginal_dub_value"] for a in best_plan_tuple[0]),
            best_plan_tuple[1],
            -best_plan_tuple[4],
        )
        if cur_score > best_score:
            best_plan_tuple = trial

    step2_actions, coal_working, steel_working, coal_spent, steel_converted, res_coupon_used = best_plan_tuple
    for act in step2_actions:
        working_owned.add(act["ship_id"])
        scrubbed_ship_ids.append(act["ship_id"])
        dubs_saved_vs_blind += act["marginal_dub_value"]

    # Stochastic Community Token Veteran container check (overlap with Santa pool!)
    vet_cfg = (catalog.get("stochastic_containers") or {}).get("veteran_recruiting")
    vet_advice: dict[str, Any] | None = None
    if vet_cfg and community_tokens >= int(vet_cfg["cost_community_tokens"]):
        vet_overlap = [
            int(sid)
            for sid in vet_cfg["ship_ids"]
            if int(sid) not in working_owned
            and any(int(e["ship_id"]) == int(sid) for pk in POOL_KEYS for e in santa_pools[pk])
        ]
        if vet_overlap:
            n_vet = community_tokens // int(vet_cfg["cost_community_tokens"])
            vet_advice = {
                "affordable_containers": n_vet,
                "cost_per_container": int(vet_cfg["cost_community_tokens"]),
                "unowned_overlap_ship_ids": vet_overlap,
                "ship_drop_rate": int(vet_cfg["ship_drop_bp"]) / 10000.0,
                "note_en": f"{n_vet} Veteran Recruiting containers available (4% ship chance; overlaps {len(vet_overlap)} unowned Santa-pool ships).",
                "note_zh": f"可用社区代币兑换 {n_vet} 个老兵招募箱（4% 船率，含 {len(vet_overlap)} 艘未拥有圣诞船池战舰）。",
            }

    steps.append(
        {
            "step": 2,
            "id": "resource_scrub",
            "title_en": "Non-Premium Resource Scrubbing (Coal, Coupons & Community Tokens)",
            "title_zh": "第二步：煤炭/优惠券/社区代币免费清池",
            "actions": step2_actions,
            "veteran_container_option": vet_advice,
            "steel_guardrail": {
                "steel_to_coal_enabled": allow_steel_to_coal,
                "steel_scrub_enabled": allow_steel_scrub,
                "steel_converted_to_coal": steel_converted,
                "ending_steel": steel_working,
                "steel_reserve_goal": steel_reserve_goal,
                "meets_goal": steel_working >= steel_reserve_goal,
                "note_en": "Regular 15.11 Santa pool has 0 direct Steel/RB ships; Steel is preserved unless 1:10 Steel→Coal opt-in is enabled.",
                "note_zh": "15.11 常规圣诞船池不含钢铁/研发局直购船；默认保留全部钢铁，仅在开启 1:10 钢换煤时动用。",
            },
            "summary": {
                "ships_scrubbed": len(step2_actions),
                "coal_spent": coal_spent,
                "steel_converted": steel_converted,
                "resource_coupon_used": res_coupon_used,
            },
        }
    )

    # ------------------------------------------------------------------
    # STEP 3: Direct Doubloon Purchase vs. Crate Roll Break-Even (Marginal Dubs!)
    # ------------------------------------------------------------------
    dubs_working = dubs
    dub_coupon_used = False
    dub_buy_actions: list[dict[str, Any]] = []
    dub_skip_examples: list[dict[str, Any]] = []

    dub_candidates: list[dict[str, Any]] = []
    for pkey in POOL_KEYS:
        for entry in santa_pools[pkey]:
            sid = int(entry["ship_id"])
            if sid in working_owned:
                continue
            d_price = entry.get("armory_doubloons")
            if d_price is None:
                continue
            meta = fallback_ships.get(str(sid)) or {}
            dub_candidates.append(
                {
                    "ship_id": sid,
                    "pool": pkey,
                    "name_en": meta.get("name_en") or f"Ship-{sid}",
                    "name_zh": meta.get("name_zh") or meta.get("name_en") or f"Ship-{sid}",
                    "tier": int(meta.get("tier") or 0),
                    "dubs_base": int(d_price),
                    "doubloon_coupon_eligible": bool(entry.get("doubloon_coupon_eligible")),
                    "is_wishlist": sid in wishlist,
                }
            )

    # Evaluate cheapest direct Doubloon candidates first (highest positive savings vs crate EV)
    dub_candidates.sort(key=lambda x: (x["dubs_base"], -int(x["is_wishlist"])))

    dubs_spent_direct = 0
    for cand in dub_candidates:
        rem_map = _pool_remaining_counts(working_owned)
        total_rem_now = sum(rem_map.values())
        if total_rem_now <= 0:
            break
        v_dub = _marginal_dub_value(cand["pool"], working_owned)
        can_use_coupon = has_dub_coupon and not dub_coupon_used and cand["doubloon_coupon_eligible"]
        discounted = int(round(cand["dubs_base"] * 0.75)) if can_use_coupon else cand["dubs_base"]

        # Exact expected crate cost to hit THIS specific ship from current Mega pity & single/pack pricing
        p_ship_mega = sum(mega_weights_tuple) / 10000.0
        opens_first = expected_opens_per_ship(p_ship_mega, mega_pity_limit, mega_pity_now)
        # If 1 open guarantees the sole remaining ship, cost is at most 1 single Mega (1250 Dubs)!
        unit_cost_eff = 1250.0 if opens_first <= 1.0 + 1e-9 else mega_unit_dub
        cost_first_ship = unit_cost_eff * opens_first

        if cand["is_wishlist"] and goal == "snipe_wishlist":
            rem_in_pool = max(1, rem_map[cand["pool"]])
            active_bp = sum(mega_weights_bp[k] for k in POOL_KEYS if rem_map[k] > 0)
            p_pool = (mega_weights_bp[cand["pool"]] / active_bp) if active_bp > 0 else 1.0
            # Expected ships before hitting this specific ship: 1 + (rem_in_pool - 1)/2 within pool, scaled by 1/p_pool
            if total_rem_now == 1:
                threshold = cost_first_ship
            else:
                expected_other_ships = ((rem_in_pool - 1) / 2.0) / max(1e-9, p_pool) + max(0.0, (1.0 / max(1e-9, p_pool)) - 1.0)
                threshold = cost_first_ship + expected_other_ships * gross_dubs_per_ship
        elif total_rem_now == 1:
            threshold = cost_first_ship
        else:
            threshold = v_dub

        if discounted < threshold:
            if dubs_working >= discounted:
                dubs_working -= discounted
                dubs_spent_direct += discounted
                if can_use_coupon:
                    dub_coupon_used = True
                working_owned.add(cand["ship_id"])
                scrubbed_ship_ids.append(cand["ship_id"])
                net_save = max(0.0, threshold - discounted)
                dubs_saved_vs_blind += net_save
                dub_buy_actions.append(
                    {
                        "kind": "buy_doubloon_ship",
                        **cand,
                        "dubs_cost_final": discounted,
                        "used_doubloon_coupon_25": can_use_coupon,
                        "marginal_crate_ev_dubs": round(threshold, 1),
                        "net_dubs_saved": round(net_save, 1),
                        "verdict": "buy_direct",
                    }
                )
        elif len(dub_skip_examples) < 5:
            dub_skip_examples.append(
                {
                    **cand,
                    "dubs_cost_final": discounted,
                    "marginal_crate_ev_dubs": round(threshold, 1),
                    "verdict": "roll_instead",
                }
            )

    steps.append(
        {
            "step": 3,
            "id": "direct_doubloon_scrub",
            "title_en": "Direct Doubloon & 25% Coupon Break-Even Scrub",
            "title_zh": "第三步：达布隆直购与 25% 船券回本线筛查",
            "benchmark_crate_dubs_per_ship": round(gross_dubs_per_ship, 1),
            "benchmark_net_dubs_per_ship": round(net_dubs_per_ship, 1),
            "byproduct_tradeoff_en": (
                "Note: Scrubbing low-tier ships with Doubloons saves raw Doubloons per ship, but forfeits ~0.58 Golden Gifts + Coal/Boosters/Premium per skipped ship roll. Prefer Coal scrubbing (Step 2) if you value Golden Gifts & boosters."
            ),
            "byproduct_tradeoff_zh": (
                "提示：用金币直购低级船虽能省少量金币，但每跳过一艘船会少开约 5.8 个大箱子（损失约 0.58 个黄金箱及煤炭/加成卡/高账等副产物）。若看重黄金箱与副产物，建议仅用煤炭清池（第二步）。"
            ),
            "actions": dub_buy_actions,
            "roll_instead_examples": dub_skip_examples,
            "summary": {
                "ships_bought_direct": len(dub_buy_actions),
                "doubloons_spent": dubs_spent_direct,
                "doubloon_coupon_used": dub_coupon_used,
            },
        }
    )

    # ------------------------------------------------------------------
    # STEP 4: Festive Token Allocation (Exact DP including Gift-99-Pity Catch)
    # ------------------------------------------------------------------
    after_scrub_counts = _pool_remaining_counts(working_owned)
    total_rem_after_scrub = sum(after_scrub_counts.values())
    token_plan = optimal_token_allocation(
        tokens=tokens_working,
        gift_pity=int(pity.get("santas_gift", 0)),
        mega_pity=int(pity.get("santas_mega_gift", 0)),
        gift_pity_limit=int(catalog["containers"]["santas_gift"]["guaranteed_ship_at"]),
        mega_pity_limit=mega_pity_limit,
        remaining_ships=total_rem_after_scrub,
    )
    steps.append(
        {
            "step": 4,
            "id": "festive_tokens",
            "title_en": "Spend Tier X Festive Tokens (After Scrubbing)",
            "title_zh": "第四步：兑换圣诞扫雪礼券（清池后再开）",
            "tokens_available": tokens_working,
            "allocation": token_plan,
        }
    )

    # ------------------------------------------------------------------
    # STEP 5: Optimal Container & Payment Mix (Doubloon Path vs Real-Money Path + 75k Birthday Cap)
    # ------------------------------------------------------------------
    golden_cfg = catalog["nested_containers"]["golden_gift"]
    rem_golden_ships = sum(
        1
        for grp in golden_cfg["ship_groups"].values()
        for sid in grp["ship_ids"]
        if int(sid) not in working_owned
    )
    bf_sid = int((golden_cfg.get("exhaustion_branch") or {}).get("ship_id") or 3539941073)
    rem_bf_ships = 0 if bf_sid in working_owned else 1
    any_ships_remaining = total_rem_after_scrub > 0 or rem_golden_ships > 0
    # Only New Jersey BF left: the route scorer can't value Battle Forged odds (Santa / Golden / BF pity),
    # so the plan never buys crates for it alone; the desktop shows the New Jersey BF calculator instead.
    bf_only_remaining = not any_ships_remaining and rem_bf_ships > 0

    def _cash_bundles_sorted(container_id: str) -> list[dict[str, Any]]:
        out = []
        for b in catalog["containers"][container_id].get("cash_bundles") or []:
            bid = str(b["id"])
            default_p = int(b["prices_minor"][cur_code])
            actual_p = max(1, int(overrides.get(bid, default_p)))
            out.append(
                {
                    "id": bid,
                    "count": int(b["count"]),
                    "price_minor": actual_p,
                    "doubloon_equivalent": int(b["doubloon_equivalent"]),
                    "bday_eligible": cur_code in (b.get("birthday_eligible_currencies") or []),
                }
            )
        # Best price per box first, larger packs breaking ties
        out.sort(key=lambda x: (x["price_minor"] / max(1, x["count"]), -x["count"]))
        return out

    def _pack_cash_boxes_detailed(
        container_id: str, budget_minor: int
    ) -> tuple[int, int, int, int, str | None, list[dict[str, Any]]]:
        """Greedy/exact pack of cash bundles for one container.
        Returns (boxes, spent_minor, best_eligible_dub_eq, best_eligible_cost_minor, best_eligible_bundle_id, packs).
        """
        if budget_minor <= 0:
            return 0, 0, 0, 0, None, []
        bundles = _cash_bundles_sorted(container_id)
        rem = budget_minor
        boxes = 0
        spent = 0
        max_bday_dubeq = 0
        max_bday_cost = 0
        max_bday_bid: str | None = None
        packs: list[dict[str, Any]] = []
        for b in bundles:
            if rem >= b["price_minor"]:
                n = rem // b["price_minor"]
                if n > 0:
                    pack_boxes = n * b["count"]
                    pack_cost = n * b["price_minor"]
                    boxes += pack_boxes
                    spent += pack_cost
                    rem -= pack_cost
                    packs.append(
                        {
                            "container_id": container_id,
                            "bundle_id": b["id"],
                            "pack_size": b["count"],
                            "pack_count": n,
                            "boxes": pack_boxes,
                            "cost_minor": pack_cost,
                            "cost_formatted": format_minor_currency(pack_cost, cur_cfg),
                            "unit_price_minor": b["price_minor"],
                        }
                    )
                    if b["bday_eligible"] and b["doubloon_equivalent"] > max_bday_dubeq:
                        max_bday_dubeq = b["doubloon_equivalent"]
                        max_bday_cost = b["price_minor"]
                        max_bday_bid = b["id"]
        return boxes, spent, max_bday_dubeq, max_bday_cost, max_bday_bid, packs

    def _split_cash_bundle_packs_for_birthday(
        packs: list[dict[str, Any]],
        bday_bundle_id: str | None,
    ) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]], int]:
        """Split purchased cash packs into the single birthday-coupon pack vs remaining regular cash packs.
        Ensures birthday_cash_minor + regular_cash_minor == total_cash_minor with zero double-counting.
        """
        bday_packs: list[dict[str, Any]] = []
        bday_cash = 0
        reg_packs: list[dict[str, Any]] = []
        reg_cash = 0
        consumed = False
        for p in packs:
            clean = {k: v for k, v in p.items() if k != "unit_price_minor"}
            if not consumed and bday_bundle_id is not None and p.get("bundle_id") == bday_bundle_id:
                consumed = True
                unit_price = int(p.get("unit_price_minor") or (p["cost_minor"] // max(1, p["pack_count"])))
                bday_packs.append(
                    {
                        **clean,
                        "pack_count": 1,
                        "boxes": p["pack_size"],
                        "cost_minor": unit_price,
                        "cost_formatted": format_minor_currency(unit_price, cur_cfg),
                    }
                )
                bday_cash += unit_price
                rem_count = int(p["pack_count"]) - 1
                if rem_count > 0:
                    rem_cost = int(p["cost_minor"]) - unit_price
                    reg_packs.append(
                        {
                            **clean,
                            "pack_count": rem_count,
                            "boxes": rem_count * int(p["pack_size"]),
                            "cost_minor": rem_cost,
                            "cost_formatted": format_minor_currency(rem_cost, cur_cfg),
                        }
                    )
                    reg_cash += rem_cost
            else:
                reg_packs.append(clean)
                reg_cash += int(p["cost_minor"])
        return bday_packs, bday_cash, reg_packs, reg_cash

    def _strip_pack_internal(packs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{k: v for k, v in p.items() if k != "unit_price_minor"} for p in packs]

    def _pack_dub_megas_detailed(avail_dubs: int) -> tuple[int, int, list[dict[str, Any]]]:
        """Pack Mega 20-pack (18750), 5-pack (5625), and 1-pack (1250). Returns (megas, dubs_spent, packs)."""
        rem = max(0, avail_dubs)
        packs: list[dict[str, Any]] = []
        total_boxes = 0
        for size, cost in ((20, 18750), (5, 5625), (1, 1250)):
            n = rem // cost
            if n > 0:
                rem -= n * cost
                total_boxes += n * size
                packs.append(
                    {
                        "container_id": "santas_mega_gift",
                        "pack_size": size,
                        "pack_count": n,
                        "boxes": n * size,
                        "doubloons": n * cost,
                    }
                )
        return total_boxes, avail_dubs - rem, packs

    def _expected_regular_ships_route(n_ultra: int, n_mega: int, n_gift: int = 0) -> float:
        if total_rem_after_scrub <= 0:
            return 0.0
        u_pity = max(0, min(6, int(pity.get("santas_ultra_gift", 0))))
        m_pity = mega_pity_now
        g_pity = max(0, min(99, int(pity.get("santas_gift", 0))))
        u_exp = _expected_ships_from_fixed_opens(
            n_ultra, base_prob=0.32, pity_limit=7, start_pity=u_pity, max_ships=total_rem_after_scrub
        )
        rem_after_u = max(0, total_rem_after_scrub - int(math.floor(u_exp)))
        m_exp = _expected_ships_from_fixed_opens(
            n_mega, base_prob=0.16, pity_limit=15, start_pity=m_pity, max_ships=rem_after_u
        )
        rem_after_m = max(0, rem_after_u - int(math.floor(m_exp)))
        g_exp = _expected_ships_from_fixed_opens(
            n_gift, base_prob=0.025, pity_limit=100, start_pity=g_pity, max_ships=rem_after_m
        )
        return min(float(total_rem_after_scrub), u_exp + m_exp + g_exp)

    g_pity_lim = int(golden_cfg.get("guaranteed_ship_at") or 10)
    g_base_prob = (
        sum(
            int(o.get("weight_bp") or 0)
            for o in (golden_cfg.get("slots") or [{}])[0].get("outcomes", [])
            if o.get("type") == "nested_ship_group"
        )
        / 10000.0
    ) or 0.10
    golden_eff_ship_rate = 1.0 / expected_opens_per_ship(g_base_prob, g_pity_lim, 0)
    ultra_non_pity_frac = 1.0 - (0.68**6) / expected_opens_per_ship(0.32, 7, 0)
    mega_non_pity_frac = 1.0 - (0.84**14) / expected_opens_per_ship(0.16, 15, 0)
    gift_non_pity_frac = 1.0 - (0.975**99) / expected_opens_per_ship(0.025, 100, 0)

    def _expected_golden_ships_route(n_ultra: int, n_mega: int, n_gift: int = 0) -> float:
        cap = float(rem_golden_ships + rem_bf_ships)
        if cap <= 0:
            return 0.0
        u_pity = max(0, min(6, int(pity.get("santas_ultra_gift", 0))))
        m_pity = mega_pity_now
        # A box guaranteed to trigger regular-ship pity cannot roll the Golden Gift slot
        eff_u = max(0, n_ultra - (1 if (total_rem_after_scrub > 0 and u_pity == 6 and n_ultra >= 1) else 0))
        eff_m = max(0, n_mega - (1 if (total_rem_after_scrub > 0 and m_pity == 14 and n_mega >= 1) else 0))
        exp_gifts = (
            eff_u * ultra_non_pity_frac * 0.20
            + eff_m * mega_non_pity_frac * 0.10
            + n_gift * gift_non_pity_frac * 0.01
        )
        return min(cap, exp_gifts * golden_eff_ship_rate)

    ultra_bundles = _cash_bundles_sorted("santas_ultra_gift")
    mega_bundles = _cash_bundles_sorted("santas_mega_gift")
    ultra_any_bday_ok = any(b["bday_eligible"] for b in ultra_bundles)
    mega_any_bday_ok = any(b["bday_eligible"] for b in mega_bundles)

    bday_bonus_dubs = 0
    cash_spent_minor = 0
    dubs_spent_crates = 0
    tokens_spent = int(token_plan.get("tokens_spent") or 0)
    plan_boxes = {
        "santas_ultra_gift": 0,
        "santas_mega_gift": int(token_plan["mega_boxes"]),
        "santas_gift": int(token_plan["gift_boxes"]),
    }
    route_comparisons: list[dict[str, Any]] = []
    recommended_route = "no_purchase_needed" if not any_ships_remaining else "doubloon_mega_20"
    winner_breakdown: dict[str, Any] = {
        "birthday_covered": {
            "used": False,
            "mode": "none",
            "cash_minor": 0,
            "cash_formatted": format_minor_currency(0, cur_cfg),
            "base_doubloons": 0,
            "bonus_doubloons": 0,
            "total_doubloons": 0,
            "hit_cap": False,
            "packs": [],
        },
        "doubloon_crates": {
            "doubloons_spent": 0,
            "from_birthday_doubloons": 0,
            "from_existing_doubloons": 0,
            "total_boxes": 0,
            "packs": [],
        },
        "regular_cash_crates": {
            "cash_minor": 0,
            "cash_formatted": format_minor_currency(0, cur_cfg),
            "total_boxes": 0,
            "packs": [],
        },
    }

    if any_ships_remaining:
        # Compare candidate routes using combined starting Doubloons + cash budget
        candidates_eval: list[dict[str, Any]] = []

        if payment_path == "doubloons" or cash_budget_minor <= 0:
            m_dub, d_spent, d_packs = _pack_dub_megas_detailed(dubs_working)
            dubs_spent_crates = d_spent
            dubs_working -= d_spent
            plan_boxes["santas_mega_gift"] += m_dub
            recommended_route = "doubloon_mega_20"
            winner_breakdown["doubloon_crates"] = {
                "doubloons_spent": d_spent,
                "from_birthday_doubloons": 0,
                "from_existing_doubloons": d_spent,
                "total_boxes": m_dub,
                "packs": d_packs,
            }
        else:
            # Candidate A: Birthday Doubloon Top-Up (executable multiples of 500 Dubs, cap 75,000) + combined starting Dubs
            if birthday_coupon_mode == "doubloon_topup":
                step_dubs = 500
                step_price_minor = max(1, int(round(step_dubs * ref_minor_per_dub)))
                cap_base = min(bday_max_bonus, max(0, int(birthday_topup_dubs)))
                max_steps = min(cap_base // step_dubs, cash_budget_minor // step_price_minor)
                base_bought = max_steps * step_dubs
                if base_bought > 0:
                    bday_cost_minor = int(round(base_bought * ref_minor_per_dub))
                    combined_dubs = dubs_working + base_bought * 2
                    m_from_dubs, d_spent, dub_packs = _pack_dub_megas_detailed(combined_dubs)
                    rem_cash = cash_budget_minor - bday_cost_minor

                    # Evaluate mixed remainder cash fills: Ultra-first (+ Mega remainder) vs Mega-first (+ Ultra remainder)
                    u1, u1_cost, _, _, _, u1_packs = _pack_cash_boxes_detailed("santas_ultra_gift", rem_cash)
                    m1, m1_cost, _, _, _, m1_packs = _pack_cash_boxes_detailed("santas_mega_gift", rem_cash - u1_cost)
                    opt1_exp_s = _expected_regular_ships_route(u1, m_from_dubs + m1)
                    opt1_exp_g = _expected_golden_ships_route(u1, m_from_dubs + m1)
                    opt1_eff = opt1_exp_s + opt1_exp_g
                    opt1_cost = u1_cost + m1_cost

                    m2, m2_cost, _, _, _, m2_packs = _pack_cash_boxes_detailed("santas_mega_gift", rem_cash)
                    u2, u2_cost, _, _, _, u2_packs = _pack_cash_boxes_detailed("santas_ultra_gift", rem_cash - m2_cost)
                    opt2_exp_s = _expected_regular_ships_route(u2, m_from_dubs + m2)
                    opt2_exp_g = _expected_golden_ships_route(u2, m_from_dubs + m2)
                    opt2_eff = opt2_exp_s + opt2_exp_g
                    opt2_cost = m2_cost + u2_cost

                    if (opt2_eff, -opt2_cost) > (opt1_eff, -opt1_cost):
                        extra_ultra = u2
                        extra_mega = m2
                        extra_cash_cost = opt2_cost
                        extra_cash_packs = _strip_pack_internal(m2_packs + u2_packs)
                        exp_s = opt2_exp_s
                        exp_g = opt2_exp_g
                    else:
                        extra_ultra = u1
                        extra_mega = m1
                        extra_cash_cost = opt1_cost
                        extra_cash_packs = _strip_pack_internal(u1_packs + m1_packs)
                        exp_s = opt1_exp_s
                        exp_g = opt1_exp_g

                    m_total = m_from_dubs + extra_mega
                    tot_cash = bday_cost_minor + extra_cash_cost
                    eff_ships = exp_s + exp_g
                    bday_dubs_total = base_bought * 2
                    # Only recommend/charge a top-up route if it actually acquires at least 1 crate
                    if m_total + extra_ultra > 0:
                        breakdown_a = {
                            "birthday_covered": {
                                "used": True,
                                "mode": "doubloon_topup",
                                "cash_minor": bday_cost_minor,
                                "cash_formatted": format_minor_currency(bday_cost_minor, cur_cfg),
                                "base_doubloons": base_bought,
                                "bonus_doubloons": base_bought,
                                "total_doubloons": bday_dubs_total,
                                "hit_cap": base_bought >= bday_max_bonus,
                                "packs": [],
                            },
                            "doubloon_crates": {
                                "doubloons_spent": d_spent,
                                "from_birthday_doubloons": min(d_spent, bday_dubs_total),
                                "from_existing_doubloons": max(0, d_spent - bday_dubs_total),
                                "total_boxes": m_from_dubs,
                                "packs": dub_packs,
                            },
                            "regular_cash_crates": {
                                "cash_minor": extra_cash_cost,
                                "cash_formatted": format_minor_currency(extra_cash_cost, cur_cfg),
                                "total_boxes": extra_ultra + extra_mega,
                                "packs": extra_cash_packs,
                            },
                        }
                        comp_item = {
                            "route_id": "birthday_topup_mega",
                            "label_en": f"Birthday 100% Top-Up (up to {bday_max_bonus:,} cap) → Combined Doubloons Mega Packs",
                            "label_zh": f"生日 100% 返利买达布隆（上限 {bday_max_bonus:,}）→ 合并达布隆买超级礼物",
                            "cash_minor": tot_cash,
                            "cash_formatted": format_minor_currency(tot_cash, cur_cfg),
                            "boxes_gained": {"santas_mega_gift": m_total, "santas_ultra_gift": extra_ultra},
                            "expected_ships": round(exp_s, 2),
                            "expected_regular_ships": round(exp_s, 2),
                            "expected_golden_ships": round(exp_g, 2),
                            "expected_total_ships": round(eff_ships, 2),
                            "cost_per_ship_minor": int(round(tot_cash / eff_ships)) if eff_ships > 0 else 0,
                            "cost_per_ship_formatted": format_minor_currency(
                                int(round(tot_cash / eff_ships)) if eff_ships > 0 else 0, cur_cfg
                            ),
                            "purchase_breakdown": breakdown_a,
                        }
                        route_comparisons.append(comp_item)
                        candidates_eval.append(
                            {
                                "route_id": "birthday_topup_mega",
                                "score": (eff_ships, -tot_cash),
                                "cash_spent": tot_cash,
                                "ultra": extra_ultra,
                                "mega": m_total,
                                "bday_bonus": base_bought,
                                "ending_dubs": combined_dubs - d_spent,
                                "dubs_spent": d_spent,
                                "breakdown": breakdown_a,
                            }
                        )

            # Candidate B: Direct Cash Ultra (all bundle sizes 20/5/1) + saved Doubloons (+ cash_bundle birthday bonus if eligible)
            u_boxes, u_cost, u_bday_eq, _u_bday_cost, u_bday_bid, u_packs = _pack_cash_boxes_detailed(
                "santas_ultra_gift", cash_budget_minor
            )
            rem_after_u = cash_budget_minor - u_cost
            m_fill_u, m_fill_u_cost, m_fill_eq, _m_fill_cost, m_fill_bid, m_fill_packs = _pack_cash_boxes_detailed(
                "santas_mega_gift", rem_after_u
            )
            best_b_bid = (u_bday_bid if u_bday_eq >= m_fill_eq else m_fill_bid) if birthday_coupon_mode == "cash_bundle" else None
            bday_u_bonus = (
                min(bday_max_bonus, max(u_bday_eq, m_fill_eq))
                if birthday_coupon_mode == "cash_bundle"
                else 0
            )
            m_from_dubs_u, d_spent_u, d_packs_u = _pack_dub_megas_detailed(dubs_working + bday_u_bonus)
            tot_u_cash = u_cost + m_fill_u_cost
            tot_u_megas = m_fill_u + m_from_dubs_u
            if u_boxes > 0 or tot_u_megas > 0:
                exp_s_u = _expected_regular_ships_route(u_boxes, tot_u_megas)
                exp_g_u = _expected_golden_ships_route(u_boxes, tot_u_megas)
                eff_ships_u = exp_s_u + exp_g_u
                bday_packs_b, bday_cash_b, reg_packs_b, reg_cash_b = _split_cash_bundle_packs_for_birthday(
                    u_packs + m_fill_packs, best_b_bid if bday_u_bonus > 0 else None
                )
                reg_boxes_b = sum(int(p["boxes"]) for p in reg_packs_b)
                breakdown_b = {
                    "birthday_covered": {
                        "used": bday_u_bonus > 0,
                        "mode": "cash_bundle" if bday_u_bonus > 0 else "none",
                        "cash_minor": bday_cash_b if bday_u_bonus > 0 else 0,
                        "cash_formatted": format_minor_currency(bday_cash_b if bday_u_bonus > 0 else 0, cur_cfg),
                        "base_doubloons": 0,
                        "bonus_doubloons": bday_u_bonus,
                        "total_doubloons": bday_u_bonus,
                        "hit_cap": bday_u_bonus >= bday_max_bonus,
                        "packs": bday_packs_b if bday_u_bonus > 0 else [],
                    },
                    "doubloon_crates": {
                        "doubloons_spent": d_spent_u,
                        "from_birthday_doubloons": min(d_spent_u, bday_u_bonus),
                        "from_existing_doubloons": max(0, d_spent_u - bday_u_bonus),
                        "total_boxes": m_from_dubs_u,
                        "packs": d_packs_u,
                    },
                    "regular_cash_crates": {
                        "cash_minor": reg_cash_b,
                        "cash_formatted": format_minor_currency(reg_cash_b, cur_cfg),
                        "total_boxes": reg_boxes_b,
                        "packs": reg_packs_b,
                    },
                }
                route_comparisons.append(
                    {
                        "route_id": "cash_ultra_20",
                        "label_en": "Santa's Ultra Gift Cash Bundles (Cash-Only, 2× Golden Gifts)",
                        "label_zh": "现金直购终极礼物组合包（仅限现金，双倍金色箱掉率）",
                        "cash_minor": tot_u_cash,
                        "cash_formatted": format_minor_currency(tot_u_cash, cur_cfg),
                        "boxes_gained": {"santas_mega_gift": tot_u_megas, "santas_ultra_gift": u_boxes},
                        "expected_ships": round(exp_s_u, 2),
                        "expected_regular_ships": round(exp_s_u, 2),
                        "expected_golden_ships": round(exp_g_u, 2),
                        "expected_total_ships": round(eff_ships_u, 2),
                        "cost_per_ship_minor": int(round(tot_u_cash / eff_ships_u)) if eff_ships_u > 0 else 0,
                        "cost_per_ship_formatted": format_minor_currency(
                            int(round(tot_u_cash / eff_ships_u)) if eff_ships_u > 0 else 0, cur_cfg
                        ),
                        "birthday_cash_bundle_eligible": ultra_any_bday_ok,
                        "purchase_breakdown": breakdown_b,
                    }
                )
                candidates_eval.append(
                    {
                        "route_id": "cash_ultra_20",
                        "score": (eff_ships_u, -tot_u_cash),
                        "cash_spent": tot_u_cash,
                        "ultra": u_boxes,
                        "mega": tot_u_megas,
                        "bday_bonus": bday_u_bonus,
                        "ending_dubs": dubs_working + bday_u_bonus - d_spent_u,
                        "dubs_spent": d_spent_u,
                        "breakdown": breakdown_b,
                    }
                )

            # Candidate C: Direct Cash Mega (all bundle sizes 20/5/1 — handles $5 single Mega & custom prices!)
            m_boxes, m_cost, m_bday_eq, _m_bday_cost, m_bday_bid, m_packs = _pack_cash_boxes_detailed(
                "santas_mega_gift", cash_budget_minor
            )
            bday_m_bonus = min(bday_max_bonus, m_bday_eq) if birthday_coupon_mode == "cash_bundle" else 0
            m_from_dubs_m, d_spent_m, d_packs_m = _pack_dub_megas_detailed(dubs_working + bday_m_bonus)
            tot_m_megas = m_boxes + m_from_dubs_m
            if tot_m_megas > 0:
                exp_s_m = _expected_regular_ships_route(0, tot_m_megas)
                exp_g_m = _expected_golden_ships_route(0, tot_m_megas)
                eff_ships_m = exp_s_m + exp_g_m
                bday_packs_c, bday_cash_c, reg_packs_c, reg_cash_c = _split_cash_bundle_packs_for_birthday(
                    m_packs, m_bday_bid if bday_m_bonus > 0 else None
                )
                reg_boxes_c = sum(int(p["boxes"]) for p in reg_packs_c)
                breakdown_c = {
                    "birthday_covered": {
                        "used": bday_m_bonus > 0,
                        "mode": "cash_bundle" if bday_m_bonus > 0 else "none",
                        "cash_minor": bday_cash_c if bday_m_bonus > 0 else 0,
                        "cash_formatted": format_minor_currency(bday_cash_c if bday_m_bonus > 0 else 0, cur_cfg),
                        "base_doubloons": 0,
                        "bonus_doubloons": bday_m_bonus,
                        "total_doubloons": bday_m_bonus,
                        "hit_cap": bday_m_bonus >= bday_max_bonus,
                        "packs": bday_packs_c if bday_m_bonus > 0 else [],
                    },
                    "doubloon_crates": {
                        "doubloons_spent": d_spent_m,
                        "from_birthday_doubloons": min(d_spent_m, bday_m_bonus),
                        "from_existing_doubloons": max(0, d_spent_m - bday_m_bonus),
                        "total_boxes": m_from_dubs_m,
                        "packs": d_packs_m,
                    },
                    "regular_cash_crates": {
                        "cash_minor": reg_cash_c,
                        "cash_formatted": format_minor_currency(reg_cash_c, cur_cfg),
                        "total_boxes": reg_boxes_c,
                        "packs": reg_packs_c,
                    },
                }
                route_comparisons.append(
                    {
                        "route_id": "cash_mega_20",
                        "label_en": "Santa's Mega Gift Cash Bundles",
                        "label_zh": "现金直购超级礼物组合包",
                        "cash_minor": m_cost,
                        "cash_formatted": format_minor_currency(m_cost, cur_cfg),
                        "boxes_gained": {"santas_mega_gift": tot_m_megas, "santas_ultra_gift": 0},
                        "expected_ships": round(exp_s_m, 2),
                        "expected_regular_ships": round(exp_s_m, 2),
                        "expected_golden_ships": round(exp_g_m, 2),
                        "expected_total_ships": round(eff_ships_m, 2),
                        "cost_per_ship_minor": int(round(m_cost / eff_ships_m)) if eff_ships_m > 0 else 0,
                        "cost_per_ship_formatted": format_minor_currency(
                            int(round(m_cost / eff_ships_m)) if eff_ships_m > 0 else 0, cur_cfg
                        ),
                        "birthday_cash_bundle_eligible": mega_any_bday_ok,
                        "purchase_breakdown": breakdown_c,
                    }
                )
                candidates_eval.append(
                    {
                        "route_id": "cash_mega_20",
                        "score": (eff_ships_m, -m_cost),
                        "cash_spent": m_cost,
                        "ultra": 0,
                        "mega": tot_m_megas,
                        "bday_bonus": bday_m_bonus,
                        "ending_dubs": dubs_working + bday_m_bonus - d_spent_m,
                        "dubs_spent": d_spent_m,
                        "breakdown": breakdown_c,
                    }
                )

            if candidates_eval:
                winner = max(candidates_eval, key=lambda c: c["score"])
                recommended_route = winner["route_id"]
                cash_spent_minor = winner["cash_spent"]
                plan_boxes["santas_ultra_gift"] += winner["ultra"]
                plan_boxes["santas_mega_gift"] += winner["mega"]
                bday_bonus_dubs = winner["bday_bonus"]
                dubs_spent_crates = winner["dubs_spent"]
                dubs_working = winner["ending_dubs"]
                winner_breakdown = winner["breakdown"]

    # Total expected crate ships across the ENTIRE plan (free Snowflake token crates + purchased crates)
    plan_exp_regular = round(
        _expected_regular_ships_route(
            plan_boxes["santas_ultra_gift"],
            plan_boxes["santas_mega_gift"],
            plan_boxes["santas_gift"],
        ),
        2,
    )
    plan_exp_golden = round(
        _expected_golden_ships_route(
            plan_boxes["santas_ultra_gift"],
            plan_boxes["santas_mega_gift"],
            plan_boxes["santas_gift"],
        ),
        2,
    )
    plan_exp_total = round(plan_exp_regular + plan_exp_golden, 2)

    after_rates_mega = compute_effective_pool_rates(catalog, "santas_mega_gift", after_scrub_counts)
    after_rates_ultra = compute_effective_pool_rates(catalog, "santas_ultra_gift", after_scrub_counts)

    # Starting doubloon fiat valuation for display reporting ONLY (never altered break-even!)
    dub_val_mult = 0.0 if starting_dub_valuation == "sunk" else (0.5 if starting_dub_valuation == "birthday" else 1.0)
    allocated_saved_dubs_minor = int(round((dubs_spent_direct + dubs_spent_crates) * ref_minor_per_dub * dub_val_mult))

    bday_warn_en = (
        "Birthday coupon on Santa cash bundles is disabled until regional Web Premium Shop checkout eligibility is verified for that SKU."
        if birthday_coupon_mode == "cash_bundle" and not (ultra_any_bday_ok or mega_any_bday_ok)
        else ""
    )
    bday_warn_zh = (
        "现金圣诞礼包的生日返利券需待对应区服网页特惠商城结账资格确认后才可启用。"
        if bday_warn_en
        else ""
    )

    steps.append(
        {
            "step": 5,
            "id": "container_mix",
            "title_en": "Optimal Container Mix & Payment Path",
            "title_zh": "第五步：最优补给箱组合与支付路径",
            "payment_path": payment_path,
            "birthday_coupon_mode": birthday_coupon_mode,
            "birthday_bonus_doubloons": bday_bonus_dubs,
            "birthday_cash_bundle_warning": bday_warn_en,
            "birthday_cash_bundle_warning_en": bday_warn_en,
            "birthday_cash_bundle_warning_zh": bday_warn_zh,
            "recommended_route": recommended_route,
            "recommended_boxes": plan_boxes,
            "free_token_boxes": {
                "santas_mega_gift": int(token_plan["mega_boxes"]),
                "santas_gift": int(token_plan["gift_boxes"]),
            },
            "budget_minor": cash_budget_minor,
            "budget_formatted": format_minor_currency(cash_budget_minor, cur_cfg),
            "expected_regular_ships": plan_exp_regular,
            "expected_golden_ships": plan_exp_golden,
            "expected_total_ships": plan_exp_total,
            "bf_only_remaining": bf_only_remaining,
            "purchase_breakdown": winner_breakdown,
            "route_comparisons": route_comparisons,
        }
    )

    savings_minor = int(round(dubs_saved_vs_blind * ref_minor_per_dub))
    return {
        "season_id": catalog["season_id"],
        "currency": cur_code,
        "currency_symbol": cur_cfg["symbol"],
        "minor_unit_exponent": cur_exp,
        "goal": goal,
        "payment_path": payment_path,
        "scrubbed_ship_ids": scrubbed_ship_ids,
        "pool_shift": {
            "before_counts": before_counts,
            "after_counts": after_scrub_counts,
            "mega_before": before_rates_mega["pools"],
            "mega_after": after_rates_mega["pools"],
            "ultra_before": before_rates_ultra["pools"],
            "ultra_after": after_rates_ultra["pools"],
        },
        "savings": {
            "doubloons_saved": round(dubs_saved_vs_blind, 1),
            "fiat_saved_minor": savings_minor,
            "fiat_saved_formatted": format_minor_currency(savings_minor, cur_cfg),
        },
        "ledger": {
            "upfront_cash_minor": cash_spent_minor,
            "upfront_cash_formatted": format_minor_currency(cash_spent_minor, cur_cfg),
            "saved_doubloons_valuation_minor": allocated_saved_dubs_minor,
            "saved_doubloons_valuation_formatted": format_minor_currency(allocated_saved_dubs_minor, cur_cfg),
            "consumed": {
                "doubloons": dubs_spent_direct + dubs_spent_crates,
                "coal": coal_spent,
                "steel": steel_converted,
                "credits": est_credits_spent,
                "festive_tokens": tokens_spent,
            },
            "ending_balances": {
                "cash_minor": max(0, cash_budget_minor - cash_spent_minor),
                "cash_formatted": format_minor_currency(max(0, cash_budget_minor - cash_spent_minor), cur_cfg),
                "doubloons": dubs_working,
                "coal": coal_working,
                "steel": steel_working,
                "credits": credits_working,
                "free_xp": free_xp,
                "research_points": research_points,
                "festive_tokens": max(0, tokens_working - tokens_spent),
            },
        },
        "steps": steps,
    }
