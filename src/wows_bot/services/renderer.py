"""Hardened Playwright Chromium HTML -> image renderer with crash auto-recovery."""

from __future__ import annotations

import asyncio
import base64
import contextlib
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, Undefined, select_autoescape
from loguru import logger
from playwright.async_api import Browser, Playwright, Route, async_playwright
from playwright.async_api import Error as PlaywrightError

from wows_bot.config import ALLOWED_WG_ICON_SUFFIXES, Settings
from wows_bot.db.repository import ShipMeta
from wows_bot.i18n import I18n
from wows_bot.services.pr import classify_pr, win_rate_color
from wows_bot.services.rating import classify_rating, impact_pr_to_rating_v2, pr_to_rating

ROMAN_TIERS: dict[int, str] = {
    1: "I",
    2: "II",
    3: "III",
    4: "IV",
    5: "V",
    6: "VI",
    7: "VII",
    8: "VIII",
    9: "IX",
    10: "X",
    11: "★",
}


async def _wg_cdn_route_filter(route: Route) -> None:
    """Allow only HTTPS image GETs to official WG CDN hosts; abort everything else (SSRF guard)."""
    req = route.request
    if req.method != "GET" or req.resource_type != "image":
        await route.abort()
        return
    parsed = urlparse(req.url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and any(host.endswith(s) for s in ALLOWED_WG_ICON_SUFFIXES):
        await route.continue_()
    else:
        await route.abort()


class CardRenderer:
    def __init__(self, settings: Settings, i18n: I18n) -> None:
        self.settings = settings
        self.i18n = i18n
        self._sem = asyncio.Semaphore(max(1, settings.render_concurrency))
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._start_lock = asyncio.Lock()
        self._base_css = (settings.templates_dir / "base.css").read_text(encoding="utf-8")
        badge_path = settings.templates_dir.parent / "assets" / "bot-badge-96.png"
        if badge_path.exists():
            b64 = base64.b64encode(badge_path.read_bytes()).decode("ascii")
            self._brand_icon_uri = f"data:image/png;base64,{b64}"
        else:
            self._brand_icon_uri = ""

        self._jinja = Environment(
            loader=FileSystemLoader(str(settings.templates_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        def _safe_float(v: Any) -> float | None:
            if v is None or isinstance(v, Undefined):
                return None
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            return f

        def _rating_from_pr_filter(v: Any, _wr: Any = None) -> float:
            """PR-only fallback rating matching backend `pr_to_rating` (never blends WR)."""
            pr_f = _safe_float(v)
            if pr_f is None or pr_f <= 0:
                return 0.0
            return round(pr_to_rating(pr_f), 1)

        self._jinja.filters["intcomma"] = lambda v: f"{int(round(_safe_float(v) or 0)):,}"
        self._jinja.filters["roman"] = lambda t: ROMAN_TIERS.get(int(_safe_float(t) or 0), str(t or ""))
        self._jinja.filters["pr_color"] = lambda v: classify_pr(_safe_float(v) or 0).color
        self._jinja.filters["pr_tier_key"] = lambda v: classify_pr(_safe_float(v) or 0).tier_key
        self._jinja.filters["rating_from_pr"] = _rating_from_pr_filter
        self._jinja.filters["rating_color"] = lambda s: classify_rating(_safe_float(s))[1]

    def is_healthy(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def start(self) -> None:
        async with self._start_lock:
            if self._browser is not None and self._browser.is_connected():
                return
            await self._cleanup_unlocked()
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-gpu",
                ],
            )
            self._browser.on("disconnected", self._on_disconnected)
            logger.info("Playwright Chromium renderer started (concurrency={})", self.settings.render_concurrency)

    def _on_disconnected(self) -> None:
        logger.warning("Playwright Chromium disconnected; will auto-relaunch on next render")
        self._browser = None

    async def _cleanup_unlocked(self) -> None:
        if self._browser is not None:
            with contextlib.suppress(Exception):
                await self._browser.close()
            self._browser = None
        if self._pw is not None:
            with contextlib.suppress(Exception):
                await self._pw.stop()
            self._pw = None

    async def close(self) -> None:
        async with self._start_lock:
            await self._cleanup_unlocked()

    def render_html(self, template_name: str, context: dict[str, Any], lang: str = "zh") -> str:
        tpl = self._jinja.get_template(template_name)
        return tpl.render(
            **context,
            base_css=self._base_css,
            brand_icon_uri=self._brand_icon_uri,
            lang=lang,
            cat=self.i18n.catalog(lang),
            t=lambda key, **kw: self.i18n.t(key, lang=lang, **kw),
        )

    async def render_image(
        self,
        template_name: str,
        context: dict[str, Any],
        *,
        lang: str = "zh",
        width: int = 1080,
    ) -> bytes:
        html = self.render_html(template_name, context, lang=lang)
        for attempt in range(2):
            if not self.is_healthy():
                await self.start()
            try:
                return await self._render_once(html, width=width)
            except PlaywrightError as exc:
                if attempt == 0:
                    logger.warning("Chromium render failed ({}); recycling browser and retrying", type(exc).__name__)
                    await self.close()
                    continue
                raise
        raise RuntimeError("Render retry loop exhausted")

    async def _render_once(self, html: str, *, width: int) -> bytes:
        async with self._sem:
            if not self.is_healthy():
                await self.start()
            assert self._browser is not None
            ctx = await self._browser.new_context(
                viewport={"width": width, "height": 600},
                device_scale_factor=2,
                java_script_enabled=False,
            )
            try:
                await ctx.route("**/*", _wg_cdn_route_filter)
                page = await ctx.new_page()
                await page.set_content(
                    html,
                    wait_until="domcontentloaded",
                    timeout=int(self.settings.render_timeout_seconds * 1000),
                )
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=2500)
                card = page.locator(".card-root")
                img_type = self.settings.render_image_format
                kwargs: dict[str, Any] = {"type": img_type}
                if img_type == "jpeg":
                    kwargs["quality"] = 92
                if await card.count() > 0:
                    return await card.first.screenshot(**kwargs)
                return await page.screenshot(full_page=True, **kwargs)
            finally:
                await ctx.close()

    async def render_match_group(
        self,
        group: dict[str, Any],
        ships_meta: dict[int, ShipMeta],
        *,
        lang: str = "zh",
    ) -> bytes:
        """Render either a solo match card or a combined 2/3-player division match card."""
        enriched_records = []
        total_damage = 0
        total_frags = 0
        total_xp = 0
        total_potential = 0
        pr_vals: list[float] = []
        impact_pr_vals: list[float] = []
        impact_rating_vals: list[float] = []

        for rec in group["records"]:
            meta = ships_meta.get(rec["ship_id"])
            b_cnt = max(1, int(rec["battles_delta"]))
            classic_raw = float(rec.get("classic_pr") or rec.get("pr_value") or 0)
            pr_info = classify_pr(classic_raw)
            raw_impact_pr = rec.get("impact_pr")
            impact_pr_info = classify_pr(float(raw_impact_pr)) if raw_impact_pr is not None else None

            raw_impact_rating = rec.get("impact_rating")
            if raw_impact_rating is not None:
                raw_eff_rating = float(raw_impact_rating)
                eff_rating = round(raw_eff_rating, 1)
            elif raw_impact_pr is not None:
                raw_eff_rating = impact_pr_to_rating_v2(float(raw_impact_pr))
                eff_rating = round(raw_eff_rating, 1)
            elif classic_raw > 0:
                raw_eff_rating = pr_to_rating(classic_raw)
                eff_rating = round(raw_eff_rating, 1)
            else:
                raw_eff_rating = None
                eff_rating = None
            eff_rating_color = (
                rec.get("impact_rating_color")
                if raw_impact_rating is not None and rec.get("impact_rating_color")
                else (classify_rating(raw_eff_rating)[1] if raw_eff_rating is not None else "#64748b")
            )

            hit_pct = (
                round(rec["main_hits_delta"] / rec["main_shots_delta"] * 100.0, 1)
                if rec.get("main_shots_delta", 0) > 0
                else 0.0
            )
            pot_delta = int(rec.get("potential_delta") or 0)
            total_damage += int(rec["damage_delta"])
            total_frags += int(rec["frags_delta"])
            total_xp += int(rec["xp_delta"])
            total_potential += pot_delta
            if classic_raw > 0:
                pr_vals.append(classic_raw)
            if impact_pr_info is not None:
                impact_pr_vals.append(float(impact_pr_info.value))
            if raw_eff_rating is not None:
                impact_rating_vals.append(raw_eff_rating)

            signal_tier = rec.get("signal_tier") or ("api_diluted" if b_cnt > 1 else "api_exact")

            enriched_records.append(
                {
                    **rec,
                    "ship_name": meta.display_name(lang) if meta else f"#{rec['ship_id']}",
                    "ship_type": meta.ship_type if meta else "",
                    "ship_icon": meta.icon_medium if meta else "",
                    "avg_damage": int(round(rec["damage_delta"] / b_cnt)),
                    "avg_xp": int(round(rec["xp_delta"] / b_cnt)),
                    "potential_delta": pot_delta,
                    "hit_ratio": hit_pct,
                    "survived": rec.get("survived_delta", 0) > 0,
                    "pr_int": pr_info.value,
                    "pr_tier_key": pr_info.tier_key,
                    "pr_color": pr_info.color,
                    "classic_pr_int": pr_info.value,
                    "impact_pr_int": impact_pr_info.value if impact_pr_info else None,
                    "impact_pr_tier_key": impact_pr_info.tier_key if impact_pr_info else pr_info.tier_key,
                    "impact_pr_color": rec.get("impact_pr_color") or (impact_pr_info.color if impact_pr_info else pr_info.color),
                    "impact_rating": eff_rating,
                    "impact_rating_color": eff_rating_color,
                    "signal_tier": signal_tier,
                }
            )

        avg_pr = sum(pr_vals) / len(pr_vals) if pr_vals else 0.0
        avg_pr_info = classify_pr(avg_pr)
        avg_impact_pr = sum(impact_pr_vals) / len(impact_pr_vals) if impact_pr_vals else None
        avg_impact_pr_info = classify_pr(avg_impact_pr) if avg_impact_pr is not None else None
        avg_rating = round(sum(impact_rating_vals) / len(impact_rating_vals), 2) if impact_rating_vals else None
        avg_rating_color = classify_rating(avg_rating)[1] if avg_rating is not None else "#64748b"
        bt_str = datetime.fromtimestamp(group["battle_time"], tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
        ctx = {
            "group": group,
            "battle_time_str": bt_str,
            "records": enriched_records,
            "division_totals": {
                "damage": total_damage,
                "frags": total_frags,
                "potential": total_potential,
                "avg_xp": int(round(total_xp / max(1, len(enriched_records)))),
                "avg_pr": avg_pr_info.value,
                "avg_pr_tier_key": avg_pr_info.tier_key,
                "avg_pr_color": avg_pr_info.color,
                "avg_impact_pr": avg_impact_pr_info.value if avg_impact_pr_info else None,
                "avg_impact_pr_tier_key": avg_impact_pr_info.tier_key if avg_impact_pr_info else avg_pr_info.tier_key,
                "avg_impact_pr_color": avg_impact_pr_info.color if avg_impact_pr_info else avg_pr_info.color,
                "avg_impact_rating": avg_rating,
                "avg_impact_rating_color": avg_rating_color,
            },
        }
        if len(enriched_records) > 1:
            return await self.render_image("match_division.html", ctx, lang=lang, width=1160)
        return await self.render_image("match_solo.html", ctx, lang=lang, width=960)

    async def render_player_overview(self, view: dict[str, Any], *, lang: str = "zh") -> bytes:
        return await self.render_image("player_overview.html", {"view": view}, lang=lang, width=1120)

    async def render_ship_stats(self, view: dict[str, Any], *, lang: str = "zh") -> bytes:
        return await self.render_image("ship_stats.html", {"view": view}, lang=lang, width=1040)

    async def render_recent_summary(self, view: dict[str, Any], *, lang: str = "zh") -> bytes:
        return await self.render_image("recent_summary.html", {"view": view}, lang=lang, width=1120)

    async def render_ship_rank(
        self,
        *,
        realm: str,
        ship: ShipMeta,
        entries: list[dict[str, Any]],
        is_global: bool,
        lang: str = "zh",
    ) -> bytes:
        decorated = []
        for idx, e in enumerate(entries, start=1):
            pr_info = classify_pr(e.get("pr", 0))
            decorated.append(
                {
                    **e,
                    "rank": idx,
                    "win_rate_color": win_rate_color(float(e.get("win_rate", 0))),
                    "pr_color": pr_info.color,
                }
            )
        return await self.render_image(
            "ship_rank.html",
            {
                "realm": realm,
                "ship": ship,
                "ship_name": ship.display_name(lang),
                "entries": decorated,
                "is_global": is_global,
                "pr_source_label": "yuyuko" if is_global else "wows_numbers",
            },
            lang=lang,
            width=1080,
        )

    async def render_clan_info(self, view: dict[str, Any], *, lang: str = "zh") -> bytes:
        return await self.render_image("clan_info.html", {"view": view}, lang=lang, width=1040)

    async def render_snowflake_card(
        self,
        snap: dict[str, Any],
        *,
        lang: str = "zh",
    ) -> bytes:
        max_tier_count = max(
            (int(r.get("count") or 0) for r in snap["snowflakes"]["per_tier"]),
            default=1,
        )
        return await self.render_image(
            "snowflake.html",
            {"snap": snap, "max_tier_count": max(1, max_tier_count)},
            lang=lang,
            width=1080,
        )

    async def render_santa_pool_card(
        self,
        snap: dict[str, Any],
        *,
        lang: str = "zh",
    ) -> bytes:
        """Render concise Santa Ship Pool card capped at Top 8 ships/pool (CSS height <= 1350px)."""
        sp = snap["santa_pool"]
        mega_rates = sp["rates"]["santas_mega_gift"]["pools"]
        ultra_rates = sp["rates"]["santas_ultra_gift"]["pools"]
        titles = {
            "rare": ("X 级与稀有池", "Tier X & Rare"),
            "uncommon": ("VIII–IX 级池", "Tier VIII–IX"),
            "common": ("V–VII 级池", "Tier V–VII"),
        }
        pool_cards = []
        coal_unowned: list[dict[str, Any]] = []
        cheap_dub_unowned: list[dict[str, Any]] = []

        for pk in ("rare", "uncommon", "common"):
            all_items = sp["pools"][pk]
            unowned = [s for s in all_items if not s["owned"]]
            for s in unowned:
                if s["acquisition"].get("armory_coal"):
                    coal_unowned.append(s)
                if s["acquisition"].get("armory_doubloons") and int(s["acquisition"]["armory_doubloons"]) <= 5800:
                    cheap_dub_unowned.append(s)
            top = unowned[:8]
            rest = unowned[8:]
            pool_cards.append(
                {
                    "key": pk,
                    "title": titles[pk][0] if lang == "zh" else titles[pk][1],
                    "total": len(all_items),
                    "owned": len(all_items) - len(unowned),
                    "exhausted": len(unowned) == 0,
                    "ultra_base": ultra_rates[pk]["base_rate"],
                    "ultra_eff": ultra_rates[pk]["effective_rate"],
                    "ultra_mult": ultra_rates[pk]["multiplier"],
                    "mega_base": mega_rates[pk]["base_rate"],
                    "mega_eff": mega_rates[pk]["effective_rate"],
                    "top_unowned": top,
                    "overflow": len(rest),
                    "overflow_coal": sum(1 for x in rest if x["acquisition"].get("armory_coal")),
                    "overflow_dub": sum(1 for x in rest if x["acquisition"].get("armory_doubloons")),
                }
            )

        coal_unowned.sort(key=lambda x: int(x["acquisition"]["armory_coal"]))
        cheap_dub_unowned.sort(key=lambda x: int(x["acquisition"]["armory_doubloons"]))

        if coal_unowned:
            names = ", ".join(s["name_zh"] if lang == "zh" else s["name_en"] for s in coal_unowned[:3])
            coal_sum = (
                f"剩余 {len(coal_unowned)} 艘可煤购船（优先：{names}）"
                if lang == "zh"
                else f"{len(coal_unowned)} Coal pool ships left (start with: {names})"
            )
        else:
            coal_sum = "全部煤炭圣诞船已清池！" if lang == "zh" else "All Coal pool ships cleared!"

        if cheap_dub_unowned:
            names = ", ".join(s["name_zh"] if lang == "zh" else s["name_en"] for s in cheap_dub_unowned[:3])
            dub_sum = (
                f"{len(cheap_dub_unowned)} 艘低价金船（≤5,800）建议直购：{names}"
                if lang == "zh"
                else f"{len(cheap_dub_unowned)} cheap Dub ships (≤5.8k) beat Mega EV: {names}"
            )
        else:
            dub_sum = "无低价金船垫底，直接开箱更划算" if lang == "zh" else "No cheap Dub scrubbers left; roll crates!"

        toks = snap["snowflakes"]["resources"]["festive_tokens"]
        mm = snap["snowflakes"]["token_redemptions"]["max_mega"]
        tok_sum = (
            f"{toks} 礼券 → {mm['mega_boxes']} Mega + {mm['gift_boxes']} Gift（清池后再开）"
            if lang == "zh"
            else f"{toks} Tokens → {mm['mega_boxes']} Mega + {mm['gift_boxes']} Gift (open after scrub)"
        )

        return await self.render_image(
            "santa_pool.html",
            {
                "snap": snap,
                "pool_cards": pool_cards,
                "verdict": {
                    "coal_summary": coal_sum,
                    "dub_summary": dub_sum,
                    "token_summary": tok_sum,
                },
            },
            lang=lang,
            width=1160,
        )
