"""Native Discord Bot client built on discord.py (Discord API v10)."""

from __future__ import annotations

import io
import re
import time
import uuid

import discord
from loguru import logger

from wows_bot.clients.wg_api import WGApiClient, WGApiError
from wows_bot.clients.yuyuko_rank import YuyukoRankClient
from wows_bot.config import Language, Realm, Settings, normalize_realm
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import AccountAlreadyBoundError, Repository, ShipMeta
from wows_bot.i18n import I18n
from wows_bot.services.festive.service import FestiveService
from wows_bot.services.queries import (
    RECENT_MAX_DAYS,
    AmbiguousShipError,
    HiddenProfileError,
    QueryNotFoundError,
    QueryService,
)
from wows_bot.services.renderer import CardRenderer
from wows_bot.services.wg_auth import WgAuthError, WgAuthService

MENTION_RE = re.compile(r"<@!?(\d+)>")

_SELF_TOKENS = frozenset({"me", "自己", "我"})
_ME_PROMOTABLE_SUBCOMMANDS = frozenset(
    {
        "last",
        "recents",
        "单局",
        "单场近期",
        "recent",
        "近期",
        "ship",
        "单船",
        "track",
        "追踪",
        "推送",
        "snow",
        "snowflake",
        "扫雪",
        "圣诞扫雪",
        "santa",
        "pool",
        "船池",
        "圣诞船池",
    }
)
_DM_ALLOWED_CMDS = frozenset(
    {
        "wgauth",
        "授权",
        "wg授权",
        "snow",
        "snowflake",
        "扫雪",
        "圣诞扫雪",
        "santa",
        "pool",
        "船池",
        "圣诞船池",
        "help",
        "帮助",
    }
)
_CHANNEL_BIND_CMDS = frozenset({"channel", "setchannel", "设置频道"})


def normalize_command_tokens(tokens: list[str]) -> tuple[str, list[str]]:
    """Normalize command aliases like `wws me last` -> (`last`, []) and `wws last me` -> (`last`, [])."""
    if not tokens:
        return "", []
    first = tokens[0].lower()
    rest = list(tokens[1:])
    if first in _SELF_TOKENS and rest and rest[0].lower() in _ME_PROMOTABLE_SUBCOMMANDS:
        return rest[0].lower(), rest[1:]
    if first in _ME_PROMOTABLE_SUBCOMMANDS and rest and rest[0].lower() in _SELF_TOKENS:
        return first, rest[1:]
    return first, rest


def _sanitize_echo(text: str, max_len: int = 80) -> str:
    """Strip backticks, newlines, and control chars before echoing user input in chat."""
    cleaned = text.replace("`", "").replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:max_len]


class WoWSDiscordBot(discord.Client):
    def __init__(
        self,
        *,
        settings: Settings,
        repo: Repository,
        wg: WGApiClient,
        yuyuko_rank: YuyukoRankClient,
        renderer: CardRenderer,
        i18n: I18n,
        queries: QueryService | None = None,
        accounts_repo: AccountsRepository | None = None,
        wg_auth: WgAuthService | None = None,
        festive: FestiveService | None = None,
        on_ready_hook=None,
    ) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.guild_messages = True
        intents.dm_messages = True
        intents.message_content = True
        super().__init__(
            intents=intents,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=False, replied_user=True
            ),
        )

        self.settings = settings
        self.repo = repo
        self.wg = wg
        self.yuyuko_rank = yuyuko_rank
        self.renderer = renderer
        self.i18n = i18n
        self.queries = queries or QueryService(
            repo=repo, wg=wg, yuyuko_rank=yuyuko_rank, accounts_repo=accounts_repo
        )
        self.accounts_repo = accounts_repo
        self.wg_auth = wg_auth
        self.festive = festive
        self._on_ready_hook = on_ready_hook
        self._ready_once = False
        self._bot_mention_re: re.Pattern[str] | None = None
        self._cooldowns: dict[str, float] = {}
        self._wgauth_rate: dict[str, list[float]] = {}
        self._guild_member_cache: dict[int, tuple[bool, float]] = {}

    def is_gateway_healthy(self) -> bool:
        return not self.is_closed() and self.is_ready()

    async def on_ready(self) -> None:
        logger.info("Discord bot logged in as {} (id={})", self.user, getattr(self.user, "id", None))
        if self.user is not None:
            self._bot_mention_re = re.compile(rf"^<@!?{self.user.id}>\s*")
        if self.settings.default_guild_id and self.settings.default_auto_post_channel_id:
            self.repo.seed_guild_auto_post_channel_if_unset(
                self.settings.default_guild_id,
                self.settings.default_auto_post_channel_id,
                default_lang=self.settings.default_language,
            )
            logger.info(
                "Bound default Discord guild={} channel={} (restrict_to_bound_channel={})",
                self.settings.default_guild_id,
                self.settings.default_auto_post_channel_id,
                self.settings.restrict_to_bound_channel,
            )
        if not self._ready_once and self._on_ready_hook is not None:
            await self._on_ready_hook()
            self._ready_once = True

    def is_admin_user_id(self, user_id: str) -> bool:
        """Return True if `user_id` is explicitly listed in `ADMIN_USER_IDS`."""
        return str(user_id) in self.settings.admin_user_id_set

    def _is_admin(self, message: discord.Message) -> bool:
        """Check bot admin permission.

        When `ADMIN_USER_IDS` is configured, ONLY those user IDs are treated as admins
        (Discord server owner/admin roles do not bypass this list). When `ADMIN_USER_IDS`
        is empty, fall back to Discord guild administrator permissions.
        """
        user_id = str(message.author.id)
        if self.settings.admin_user_id_set:
            return user_id in self.settings.admin_user_id_set
        if message.guild is None:
            return False
        if message.guild.owner_id is not None and message.author.id == message.guild.owner_id:
            return True
        if isinstance(message.author, discord.Member):
            perms = message.author.guild_permissions
            return bool(perms.administrator or perms.manage_guild or perms.manage_channels)
        return False

    def _get_bound_channel_id(self, guild_id: str | None) -> str | None:
        if not guild_id:
            return None
        gs = self.repo.get_guild_settings(guild_id)
        if gs and gs.get("auto_post_channel_id"):
            return str(gs["auto_post_channel_id"])
        if self.settings.default_guild_id and guild_id == self.settings.default_guild_id:
            return self.settings.default_auto_post_channel_id
        return None

    def _is_banned_discord_user(self, user_id: str) -> bool:
        if self.accounts_repo is None:
            return False
        account = self.accounts_repo.get_account_by_discord_id(user_id)
        return account is not None and not account.is_active

    async def _is_member_of_default_guild(self, user_id: int) -> bool:
        if not self.settings.default_guild_id:
            return True
        guild = self.get_guild(int(self.settings.default_guild_id))
        if guild is None:
            return False
        if guild.get_member(user_id) is not None:
            return True
        now = time.monotonic()
        cached = self._guild_member_cache.get(user_id)
        if cached is not None and cached[1] > now:
            return cached[0]
        is_member = False
        try:
            member = await guild.fetch_member(user_id)
            is_member = member is not None
        except (discord.NotFound, discord.HTTPException):
            is_member = False
        if len(self._guild_member_cache) > 2000:
            self._guild_member_cache.clear()
        self._guild_member_cache[user_id] = (is_member, now + 300.0)
        return is_member

    def _should_accept_channel(self, message: discord.Message, first_token: str) -> bool:
        """Synchronous channel & DM-allowlist gate (preserved for backward-compat callers & tests)."""
        if message.guild is None:
            if first_token not in _DM_ALLOWED_CMDS:
                return False
            if self.settings.registration_mode == "guild_or_invite" and self.settings.default_guild_id:
                guild = self.get_guild(int(self.settings.default_guild_id))
                if guild is None:
                    return False
                if guild.get_member(message.author.id) is not None:
                    return True
                cached = self._guild_member_cache.get(message.author.id)
                if cached is not None and cached[1] > time.monotonic():
                    return cached[0]
                return False
            return True
        guild_id = str(message.guild.id)
        if self.settings.default_guild_id and guild_id != str(self.settings.default_guild_id):
            return False
        if not self.settings.restrict_to_bound_channel:
            return True
        bound_channel_id = self._get_bound_channel_id(guild_id)
        if not bound_channel_id:
            return True
        if str(message.channel.id) == str(bound_channel_id):
            return True
        # Allow explicit bot admins to rebind the channel from another channel
        return first_token in _CHANNEL_BIND_CMDS and self._is_admin(message)

    async def _should_accept_message_channel(self, message: discord.Message, first_token: str) -> bool:
        """Full async channel gate: resolves uncached DM senders via guild.fetch_member when intents.members is off."""
        if message.guild is None:
            if first_token not in _DM_ALLOWED_CMDS:
                return False
            if self.settings.registration_mode == "guild_or_invite":
                return await self._is_member_of_default_guild(message.author.id)
            return True
        return self._should_accept_channel(message, first_token)

    def _check_cooldown(self, user_id: str) -> float:
        now = time.monotonic()
        last = self._cooldowns.get(user_id, 0.0)
        remaining = self.settings.command_cooldown_seconds - (now - last)
        if remaining > 0:
            return remaining
        self._cooldowns[user_id] = now
        return 0.0

    async def _safe_reply(
        self,
        message: discord.Message,
        content: str | None = None,
        *,
        file: discord.File | None = None,
    ) -> None:
        try:
            ref = message.to_reference(fail_if_not_exists=False)
            await message.channel.send(content=content, file=file, reference=ref)
        except discord.HTTPException:
            if file is not None:
                file.fp.seek(0)
            await message.channel.send(content=content, file=file)

    async def deliver_image(self, channel_id: str, image_bytes: bytes, filename: str) -> str | None:
        """Send a rendered PNG/JPEG stat card to a Discord text channel."""
        cid = int(channel_id)
        channel = self.get_channel(cid)
        if channel is None:
            channel = await self.fetch_channel(cid)
        if not isinstance(channel, discord.abc.Messageable):
            raise TypeError(f"Channel {channel_id} is not messageable")
        msg = await channel.send(file=discord.File(io.BytesIO(image_bytes), filename=filename))
        return str(msg.id)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        if self.user is not None and message.author.id == self.user.id:
            return
        if (
            message.guild is not None
            and self.settings.default_guild_id
            and str(message.guild.id) != str(self.settings.default_guild_id)
        ):
            return
        content = (message.content or "").strip()
        if not content:
            return

        prefix = self.settings.command_prefix.lower()
        if self._bot_mention_re is not None:
            content = self._bot_mention_re.sub("", content).strip()

        lowered = content.lower()
        if not (lowered == prefix or lowered.startswith(prefix + " ")):
            return

        raw_args = content[len(prefix) :].strip()
        raw_split = raw_args.split()
        norm_first, _ = normalize_command_tokens(raw_split)
        first_token = norm_first or (raw_split[0].lower() if raw_split else "")
        if not await self._should_accept_message_channel(message, first_token):
            return

        guild_id = str(message.guild.id) if message.guild is not None else ""
        user_id = str(message.author.id)
        if self._is_banned_discord_user(user_id):
            return
        lang = self.repo.resolve_language(
            user_id=user_id,
            guild_id=guild_id,
            fallback=self.settings.default_language,
        )

        # Resolve optional @mention ONLY for read/admin commands
        mentioned_user_id: str | None = None
        mention_match = MENTION_RE.search(raw_args)
        if mention_match:
            mentioned_user_id = mention_match.group(1)
            raw_args = MENTION_RE.sub("", raw_args).strip()

        logger.info(
            "Command from user={} guild={} channel={} cmd={}",
            user_id,
            guild_id,
            message.channel.id,
            first_token or "help",
        )

        try:
            await self._dispatch(message, raw_args, user_id, mentioned_user_id, guild_id, lang)
        except WGApiError as exc:
            if "WG_APPLICATION_ID" in str(exc):
                await self._safe_reply(message, self.i18n.t("bot.wg_key_missing", lang=lang))
            else:
                err_id = uuid.uuid4().hex[:8]
                logger.warning("WG API error [{}]: {}", err_id, exc)
                await self._safe_reply(message, self.i18n.t("bot.error_generic", lang=lang, error_id=err_id))
        except Exception as exc:
            err_id = uuid.uuid4().hex[:8]
            logger.exception("Command failed [{}] ({})", err_id, type(exc).__name__)
            await self._safe_reply(message, self.i18n.t("bot.error_generic", lang=lang, error_id=err_id))

    async def _send_image_reply(
        self, message: discord.Message, image_bytes: bytes, stem: str
    ) -> None:
        filename = f"{stem}.{self.settings.image_file_ext}"
        await self._safe_reply(message, file=discord.File(io.BytesIO(image_bytes), filename=filename))

    async def _dispatch(
        self,
        message: discord.Message,
        raw_args: str,
        user_id: str,
        mentioned_user_id: str | None,
        guild_id: str | None,
        lang: Language,
    ) -> None:
        prefix = self.settings.command_prefix
        tokens = raw_args.split()
        if not tokens or tokens[0].lower() in ("help", "帮助"):
            await self._safe_reply(message, self.i18n.t("bot.help_text", lang=lang, prefix=prefix))
            return

        cmd, rest = normalize_command_tokens(tokens)

        # --- Language (personal for anyone; `server` requires bot admin) ---
        if cmd in ("lang", "language", "语言"):
            if not rest or rest[0].lower() not in ("zh", "en"):
                await self._safe_reply(message, self.i18n.t("bot.lang_invalid", lang=lang))
                return
            new_lang: Language = rest[0].lower()  # type: ignore[assignment]
            if len(rest) > 1 and rest[1].lower() in ("server", "guild", "服务器"):
                if not self._is_admin(message) or not guild_id:
                    await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                    return
                self.repo.upsert_guild_settings(
                    guild_id, default_lang=new_lang, fallback_lang=self.settings.default_language
                )
                await self._safe_reply(message, self.i18n.t("bot.lang_server_set", lang=new_lang))
                return
            self.repo.set_user_language(user_id, new_lang)
            await self._safe_reply(message, self.i18n.t("bot.lang_set", lang=new_lang))
            return

        # --- Admin: Approve desktop account / generate invite code (strict ADMIN_USER_IDS only!) ---
        if cmd in ("approve", "批准") and self.accounts_repo is not None:
            if not self.is_admin_user_id(user_id):
                await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                return
            if not rest:
                await self._safe_reply(message, f"Usage: `{prefix} approve <email>`")
                return
            acc = self.accounts_repo.get_account_by_email(rest[0])
            if acc is None:
                await self._safe_reply(message, f"Account `{_sanitize_echo(rest[0])}` not found.")
                return
            self.accounts_repo.set_account_approval(acc.id, approved=True, admin_actor=f"discord:{user_id}")
            await self._safe_reply(message, f"✅ Approved desktop account `{_sanitize_echo(acc.email or acc.id)}`.")
            return

        if cmd in ("invite", "邀请码") and self.accounts_repo is not None:
            if not self.is_admin_user_id(user_id):
                await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                return
            max_uses = int(rest[0]) if (rest and rest[0].isdigit()) else 1
            max_uses = max(1, min(50, max_uses))
            inv = self.accounts_repo.create_invite_code(admin_id=f"discord:{user_id}", max_uses=max_uses)
            dm_text = f"🎟️ Desktop Invite Code: `{inv['code']}` (max uses: {inv['max_uses']}, valid 7 days)"
            try:
                await message.author.send(dm_text)
                await self._safe_reply(message, "🎟️ Invite code sent to your DMs.")
            except discord.HTTPException:
                await self._safe_reply(
                    message,
                    "⚠️ Invite code generated, but I could not DM you. Enable DMs or copy it from the desktop Admin Console.",
                )
            return

        # --- Set bound / default auto-post channel (bot admin only) ---
        if cmd in _CHANNEL_BIND_CMDS:
            if not guild_id or not self._is_admin(message):
                await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                return
            self.repo.upsert_guild_settings(
                guild_id,
                auto_post_channel_id=str(message.channel.id),
                fallback_lang=self.settings.default_language,
            )
            await self._safe_reply(message, self.i18n.t("bot.channel_set", lang=lang))
            return

        # --- Bind account (always binds caller's own Discord user_id) ---
        if cmd in ("bind", "绑定"):
            if len(rest) < 2:
                await self._safe_reply(message, self.i18n.t("bot.bind_missing_args", lang=lang, prefix=prefix))
                return
            realm = normalize_realm(rest[0])
            if realm is None:
                await self._safe_reply(message, self.i18n.t("bot.bind_missing_args", lang=lang, prefix=prefix))
                return
            nick = " ".join(rest[1:]).strip()
            matches = await self.wg.search_account(realm, nick, limit=5)
            exact = next((m for m in matches if str(m.get("nickname", "")).lower() == nick.lower()), None)
            chosen = exact or (matches[0] if matches else None)
            if not chosen:
                await self._safe_reply(
                    message,
                    self.i18n.t(
                        "bot.bind_not_found",
                        lang=lang,
                        realm=self.i18n.t(f"realms.{realm}", lang=lang),
                        nickname=_sanitize_echo(nick),
                    ),
                )
                return

            aid = int(chosen["account_id"])
            real_nick = str(chosen["nickname"])
            auto_ch = self._get_bound_channel_id(guild_id)

            try:
                self.repo.bind_account(
                    discord_user_id=user_id,
                    realm=realm,
                    account_id=aid,
                    nickname=real_nick,
                    guild_id=guild_id,
                    auto_post_channel_id=auto_ch if guild_id else None,
                )
            except AccountAlreadyBoundError:
                await self._safe_reply(
                    message,
                    self.i18n.t(
                        "bot.bind_already_bound",
                        lang=lang,
                        realm=self.i18n.t(f"realms.{realm}", lang=lang),
                        nickname=real_nick,
                    ),
                )
                return
            if self.repo.dbm.poll_queue is not None:
                self.repo.dbm.poll_queue.enqueue(
                    {"type": "fetch_player_diff", "realm": realm, "account_id": aid, "nickname": real_nick}
                )
            await self._safe_reply(
                message,
                self.i18n.t(
                    "bot.bind_success",
                    lang=lang,
                    realm=self.i18n.t(f"realms.{realm}", lang=lang),
                    nickname=real_nick,
                    account_id=aid,
                ),
            )
            return

        # --- Toggle auto-post tracking (cross-user requires bot admin) ---
        if cmd in ("track", "追踪", "推送"):
            if mentioned_user_id and mentioned_user_id != user_id and not self._is_admin(message):
                await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                return
            target_uid = mentioned_user_id or user_id
            binding = self.repo.get_default_binding(target_uid)
            if binding is None:
                await self._safe_reply(message, self.i18n.t("bot.not_bound", lang=lang, prefix=prefix))
                return
            enabled = not (rest and rest[0].lower() in ("off", "0", "false", "关", "关闭"))
            if guild_id:
                designated_ch = self._get_bound_channel_id(guild_id)
                if (
                    enabled
                    and designated_ch
                    and str(message.channel.id) != str(designated_ch)
                    and not self._is_admin(message)
                ):
                    await self._safe_reply(message, self.i18n.t("bot.permission_denied", lang=lang))
                    return
                self.repo.set_subscription(
                    realm=binding.realm,
                    account_id=binding.account_id,
                    nickname=binding.nickname,
                    guild_id=guild_id,
                    channel_id=str(message.channel.id),
                    user_id=user_id,
                    enabled=enabled,
                )
            key = "bot.track_enabled" if enabled else "bot.track_disabled"
            await self._safe_reply(
                message,
                self.i18n.t(
                    key,
                    lang=lang,
                    realm=self.i18n.t(f"realms.{binding.realm}", lang=lang),
                    nickname=binding.nickname,
                ),
            )
            return

        # --- Wargaming OpenID read-only port auth (caller-only; ignores @mentions) ---
        if cmd in ("wgauth", "授权", "wg授权"):
            await self._handle_wgauth(message, rest, user_id, lang, prefix)
            return

        # --- Heavy / render commands: apply per-user cooldown ---
        remaining = self._check_cooldown(user_id)
        if remaining > 0:
            await self._safe_reply(
                message, self.i18n.t("bot.cooldown_active", lang=lang, seconds=max(1, int(round(remaining))))
            )
            return

        read_target_uid = mentioned_user_id or user_id

        # --- Last single battle / division match ---
        if cmd in ("last", "recents", "单局", "单场近期"):
            resolved = await self._resolve_target_account(rest, read_target_uid, lang)
            if isinstance(resolved, str):
                await self._safe_reply(message, resolved)
                return
            realm, aid, nick = resolved
            group = self.queries.get_last_match_group(realm, aid)
            if not group:
                sub_status = self._format_subscription_status(
                    realm, aid, guild_id, str(message.channel.id), prefix, lang
                )
                await self._safe_reply(
                    message,
                    self.i18n.t("bot.no_last_match", lang=lang, nickname=nick, sub_status=sub_status),
                )
                return
            ships_meta = self.repo.get_ships_map([r["ship_id"] for r in group["records"]])
            img = await self.renderer.render_match_group(group, ships_meta, lang=lang)
            await self._send_image_reply(message, img, f"match_{group['id']}")
            return

        # --- Daily recent ---
        if cmd in ("recent", "近期"):
            days = 7
            remaining_toks = list(rest)
            if remaining_toks and remaining_toks[-1].isdigit():
                days = max(1, min(RECENT_MAX_DAYS, int(remaining_toks.pop())))
            resolved = await self._resolve_target_account(remaining_toks, read_target_uid, lang)
            if isinstance(resolved, str):
                await self._safe_reply(message, resolved)
                return
            realm, aid, nick = resolved
            view = await self.queries.get_recent_stats(realm, aid, nick, days=days, lang=lang)
            if view is None:
                sub_status = self._format_subscription_status(
                    realm, aid, guild_id, str(message.channel.id), prefix, lang
                )
                await self._safe_reply(
                    message,
                    self.i18n.t(
                        "bot.no_recent_data", lang=lang, nickname=nick, days=days, sub_status=sub_status
                    ),
                )
                return
            img = await self.renderer.render_recent_summary(view, lang=lang)
            await self._send_image_reply(message, img, f"recent_{aid}_{days}d")
            return

        # --- Single ship stats ---
        if cmd in ("ship", "单船"):
            if not rest:
                await self._safe_reply(message, f"Usage: `{prefix} ship <ship_name>`")
                return
            realm_opt = normalize_realm(rest[0]) if len(rest) >= 3 else None
            if realm_opt:
                resolved = await self._resolve_target_account(rest[:2], read_target_uid, lang)
                ship_query = " ".join(rest[2:])
            else:
                resolved = await self._resolve_target_account([], read_target_uid, lang)
                ship_query = " ".join(rest)
            if isinstance(resolved, str):
                await self._safe_reply(message, resolved)
                return
            realm, aid, nick = resolved
            ship = await self._resolve_ship(message, ship_query, lang)
            if ship is None:
                return
            try:
                view = await self.queries.get_ship_stats(realm, aid, nick, ship, lang=lang)
            except QueryNotFoundError:
                await self._safe_reply(
                    message, self.i18n.t("bot.ship_not_found", lang=lang, query=ship.display_name(lang))
                )
                return
            img = await self.renderer.render_ship_stats(view, lang=lang)
            await self._send_image_reply(message, img, f"ship_{aid}_{ship.ship_id}")
            return

        # --- Ship leaderboard ---
        if cmd in ("ship.rank", "rank", "排行榜"):
            if len(rest) < 2:
                await self._safe_reply(message, f"Usage: `{prefix} ship.rank <na|eu|asia> <ship_name>`")
                return
            realm = normalize_realm(rest[0])
            if realm is None:
                await self._safe_reply(message, f"Usage: `{prefix} ship.rank <na|eu|asia> <ship_name>`")
                return
            ship = await self._resolve_ship(message, " ".join(rest[1:]), lang)
            if ship is None:
                return
            entries, is_global = await self.queries.get_ship_rank(realm, ship)
            if not entries:
                await self._safe_reply(
                    message, self.i18n.t("bot.ship_not_found", lang=lang, query=ship.display_name(lang))
                )
                return
            img = await self.renderer.render_ship_rank(
                realm=realm, ship=ship, entries=entries, is_global=is_global, lang=lang
            )
            await self._send_image_reply(message, img, f"rank_{realm}_{ship.ship_id}")
            return

        # --- Clan info ---
        if cmd in ("clan", "军团"):
            if len(rest) < 2:
                await self._safe_reply(message, f"Usage: `{prefix} clan <na|eu|asia> <TAG>`")
                return
            realm = normalize_realm(rest[0])
            if realm is None:
                await self._safe_reply(message, f"Usage: `{prefix} clan <na|eu|asia> <TAG>`")
                return
            tag = rest[1].strip()
            try:
                view = await self.queries.get_clan_info(realm, tag)
            except QueryNotFoundError:
                await self._safe_reply(
                    message,
                    self.i18n.t(
                        "bot.clan_not_found",
                        lang=lang,
                        realm=self.i18n.t(f"realms.{realm}", lang=lang),
                        tag=_sanitize_echo(tag),
                    ),
                )
                return
            img = await self.renderer.render_clan_info(view, lang=lang)
            await self._send_image_reply(message, img, f"clan_{realm}_{view['tag']}")
            return

        # --- Roll random ship ---
        if cmd in ("roll", "随机"):
            tier_filter: int | None = None
            type_filter: str | None = None
            for tok in rest:
                if tok.isdigit():
                    tier_filter = int(tok)
                else:
                    lt = tok.lower()
                    type_aliases = {
                        "dd": "Destroyer", "驱逐": "Destroyer",
                        "ca": "Cruiser", "cl": "Cruiser", "巡洋": "Cruiser",
                        "bb": "Battleship", "战列": "Battleship",
                        "cv": "AirCarrier", "航母": "AirCarrier",
                        "ss": "Submarine", "潜艇": "Submarine",
                    }
                    if lt in type_aliases:
                        type_filter = type_aliases[lt]
            pick = self.queries.roll_random_ship(tier=tier_filter, ship_type=type_filter)
            if pick is None:
                await self._safe_reply(message, self.i18n.t("bot.roll_empty", lang=lang))
                return
            await self._safe_reply(
                message,
                self.i18n.t(
                    "bot.roll_result",
                    lang=lang,
                    tier=pick.tier,
                    ship_name=pick.display_name(lang),
                    ship_type=self.i18n.t(f"ship_types.{pick.ship_type}", lang=lang),
                    nation=pick.nation,
                ),
            )
            return

        # --- Holiday Snowflakes (`wws snow`) & Santa Ship Pool (`wws santa`) ---
        if cmd in ("snow", "snowflake", "扫雪", "圣诞扫雪", "santa", "pool", "船池", "圣诞船池"):
            is_santa = cmd in ("santa", "pool", "船池", "圣诞船池")
            await self._handle_festive_card(
                message,
                rest=rest,
                user_id=user_id,
                mentioned_user_id=mentioned_user_id,
                lang=lang,
                prefix=prefix,
                is_santa=is_santa,
            )
            return

        # --- Default: Player overview (`wws me` or `wws <realm> <nickname>`) ---
        query_tokens = [] if cmd in _SELF_TOKENS else tokens
        resolved = await self._resolve_target_account(query_tokens, read_target_uid, lang)
        if isinstance(resolved, str):
            await self._safe_reply(message, resolved)
            return
        realm, aid, nick = resolved
        try:
            view = await self.queries.get_player_overview(
                realm, aid, fallback_nickname=nick, lang=lang
            )
        except QueryNotFoundError:
            await self._safe_reply(
                message,
                self.i18n.t(
                    "bot.bind_not_found",
                    lang=lang,
                    realm=self.i18n.t(f"realms.{realm}", lang=lang),
                    nickname=_sanitize_echo(nick),
                ),
            )
            return
        except HiddenProfileError as exc:
            await self._safe_reply(message, self.i18n.t("bot.hidden_profile", lang=lang, nickname=exc.nickname))
            return
        img = await self.renderer.render_player_overview(view, lang=lang)
        await self._send_image_reply(message, img, f"overview_{realm}_{aid}")

    def _format_subscription_status(
        self,
        realm: Realm,
        account_id: int,
        guild_id: str | None,
        channel_id: str,
        prefix: str,
        lang: Language,
    ) -> str:
        channels = self.repo.get_enabled_subscription_channels(realm, account_id, guild_id=guild_id)
        if channel_id in channels:
            return self.i18n.t("bot.sub_status_on", lang=lang)
        if channels:
            return self.i18n.t("bot.sub_status_on_other", lang=lang)
        return self.i18n.t("bot.sub_status_off", lang=lang, prefix=prefix)

    async def _resolve_target_account(
        self,
        tokens: list[str],
        target_user_id: str,
        lang: Language,
    ) -> tuple[Realm, int, str] | str:
        if not tokens:
            binding = self.repo.get_default_binding(target_user_id)
            if binding is None:
                return self.i18n.t("bot.not_bound", lang=lang, prefix=self.settings.command_prefix)
            return binding.realm, binding.account_id, binding.nickname

        realm = normalize_realm(tokens[0])
        if realm is None or len(tokens) < 2:
            return self.i18n.t("bot.help_text", lang=lang, prefix=self.settings.command_prefix)
        nick = " ".join(tokens[1:]).strip()
        matches = await self.wg.search_account(realm, nick, limit=5)
        exact = next((m for m in matches if str(m.get("nickname", "")).lower() == nick.lower()), None)
        chosen = exact or (matches[0] if matches else None)
        if not chosen:
            return self.i18n.t(
                "bot.bind_not_found",
                lang=lang,
                realm=self.i18n.t(f"realms.{realm}", lang=lang),
                nickname=_sanitize_echo(nick),
            )
        return realm, int(chosen["account_id"]), str(chosen["nickname"])

    async def _resolve_ship(
        self, message: discord.Message, query: str, lang: Language
    ) -> ShipMeta | None:
        try:
            return self.queries.resolve_ship(query)
        except QueryNotFoundError:
            await self._safe_reply(
                message, self.i18n.t("bot.ship_not_found", lang=lang, query=_sanitize_echo(query))
            )
            return None
        except AmbiguousShipError as exc:
            choices = "\n".join(f"• T{m.tier} {m.name_zh} ({m.name_en})" for m in exc.matches)
            await self._safe_reply(message, self.i18n.t("bot.ship_multiple", lang=lang, choices=choices))
            return None

    def _wgauth_rate_remaining(self, user_id: str) -> float:
        now = time.monotonic()
        window = 600.0
        stamps = [t for t in self._wgauth_rate.get(user_id, []) if now - t < window]
        self._wgauth_rate[user_id] = stamps
        if len(stamps) >= 3:
            return max(1.0, window - (now - stamps[0]))
        return 0.0

    def _record_wgauth_dm_sent(self, user_id: str) -> None:
        now = time.monotonic()
        stamps = [t for t in self._wgauth_rate.get(user_id, []) if now - t < 600.0]
        stamps.append(now)
        self._wgauth_rate[user_id] = stamps

    async def _handle_wgauth(
        self,
        message: discord.Message,
        rest: list[str],
        user_id: str,
        lang: Language,
        prefix: str,
    ) -> None:
        if self.wg_auth is None or not self.wg_auth.enabled:
            await self._safe_reply(message, self.i18n.t("bot.wgauth_disabled", lang=lang))
            return

        sub = rest[0].lower() if rest else ""

        if sub in ("confirm", "确认"):
            if len(rest) < 2:
                await self._safe_reply(message, self.i18n.t("bot.wgauth_usage", lang=lang, prefix=prefix))
                return
            try:
                saved = await self.wg_auth.confirm_discord_by_code(
                    discord_user_id=user_id,
                    confirm_code=rest[1],
                )
            except WgAuthError as exc:
                await self._safe_reply(
                    message,
                    self.i18n.t("bot.wgauth_confirm_failed", lang=lang, code=exc.code, prefix=prefix),
                )
                return
            await self._safe_reply(
                message,
                self.i18n.t(
                    "bot.wgauth_confirmed",
                    lang=lang,
                    realm=self.i18n.t(f"realms.{saved['realm']}", lang=lang),
                    nickname=_sanitize_echo(str(saved["nickname"])),
                    prefix=prefix,
                ),
            )
            return

        if sub in ("status", "list", "状态", "列表"):
            auths = self.wg_auth.list_authorizations(owner_key=user_id, fallback_owner_key=None)
            if not auths:
                await self._safe_reply(message, self.i18n.t("bot.wgauth_none", lang=lang, prefix=prefix))
                return
            lines = []
            for a in auths:
                realm_lbl = self.i18n.t(f"realms.{a['realm']}", lang=lang)
                ro = ("（只读）" if lang == "zh" else " (read-only)") if a.get("read_only") else ""
                if lang == "zh":
                    lines.append(
                        f"• **{realm_lbl}** `{_sanitize_echo(str(a['nickname']))}` "
                        f"— 状态: `{a['status']}` · 剩余 `{a['expires_in_days']}` 天{ro}"
                    )
                else:
                    lines.append(
                        f"• **{realm_lbl}** `{_sanitize_echo(str(a['nickname']))}` "
                        f"— status: `{a['status']}` · expires in `{a['expires_in_days']}d`{ro}"
                    )
            await self._safe_reply(message, "\n".join(lines))
            return

        if sub in ("revoke", "解除", "取消", "remove"):
            auths = self.wg_auth.list_authorizations(owner_key=user_id, fallback_owner_key=None)
            if not auths:
                await self._safe_reply(message, self.i18n.t("bot.wgauth_none", lang=lang, prefix=prefix))
                return
            filter_tok = rest[1].lower() if len(rest) > 1 else ""
            targets = list(auths)
            if filter_tok and filter_tok != "all":
                f_realm = normalize_realm(filter_tok)
                if f_realm is not None:
                    targets = [a for a in auths if a["realm"] == f_realm]
                elif filter_tok.isdigit():
                    targets = [a for a in auths if int(a["account_id"]) == int(filter_tok)]
                else:
                    targets = [a for a in auths if str(a["nickname"]).lower() == filter_tok]
            elif not filter_tok and len(auths) > 1:
                default_b = self.repo.get_default_binding(user_id)
                matched = (
                    [
                        a
                        for a in auths
                        if a["realm"] == default_b.realm and int(a["account_id"]) == default_b.account_id
                    ]
                    if default_b is not None
                    else []
                )
                if len(matched) == 1:
                    targets = matched
                else:
                    await self._safe_reply(
                        message, self.i18n.t("bot.wgauth_revoke_ambiguous", lang=lang, prefix=prefix)
                    )
                    return

            if not targets:
                await self._safe_reply(message, self.i18n.t("bot.wgauth_none", lang=lang, prefix=prefix))
                return

            revoked_msgs: list[str] = []
            for item in targets:
                try:
                    await self.wg_auth.revoke_authorization(
                        owner_key=user_id,
                        fallback_owner_key=None,
                        realm=item["realm"],
                        wg_account_id=int(item["account_id"]),
                        audit_actor_id=f"discord:{user_id}",
                    )
                except WgAuthError as exc:
                    await self._safe_reply(message, f"⚠️ `{exc.code}`")
                    return
                revoked_msgs.append(
                    self.i18n.t(
                        "bot.wgauth_revoked",
                        lang=lang,
                        realm=self.i18n.t(f"realms.{item['realm']}", lang=lang),
                        nickname=_sanitize_echo(str(item["nickname"])),
                    )
                )
            await self._safe_reply(message, "\n".join(revoked_msgs))
            return

        # Default: start Discord DM auth flow (`wws wgauth [na|eu|asia]`)
        realm: Realm | None = None
        if rest:
            realm = normalize_realm(rest[0])
            if realm is None:
                await self._safe_reply(message, self.i18n.t("bot.wgauth_usage", lang=lang, prefix=prefix))
                return
        if realm is None:
            default_b = self.repo.get_default_binding(user_id)
            realm = default_b.realm if default_b is not None else "na"

        wait_s = self._wgauth_rate_remaining(user_id)
        if wait_s > 0:
            await self._safe_reply(
                message,
                self.i18n.t("bot.cooldown_active", lang=lang, seconds=max(1, int(round(wait_s)))),
            )
            return

        try:
            ticket, auth_url, _confirm_code = self.wg_auth.create_discord_ticket(
                discord_user_id=user_id,
                discord_username=str(message.author),
                realm=realm,
            )
        except WgAuthError as exc:
            await self._safe_reply(message, f"⚠️ `{exc.code}`")
            return

        dm_text = self.i18n.t(
            "bot.wgauth_dm_body",
            lang=lang,
            realm=self.i18n.t(f"realms.{realm}", lang=lang),
            url=auth_url,
            prefix=prefix,
        )
        try:
            await message.author.send(dm_text)
        except (discord.Forbidden, discord.HTTPException):
            self.wg_auth.discard_discord_ticket(ticket)
            await self._safe_reply(message, self.i18n.t("bot.wgauth_dm_failed", lang=lang, prefix=prefix))
            return

        self._record_wgauth_dm_sent(user_id)
        if message.guild is not None:
            await self._safe_reply(message, self.i18n.t("bot.wgauth_dm_sent", lang=lang))

    async def _handle_festive_card(
        self,
        message: discord.Message,
        *,
        rest: list[str],
        user_id: str,
        mentioned_user_id: str | None,
        lang: Language,
        prefix: str,
        is_santa: bool,
    ) -> None:
        if self.festive is None:
            await self._safe_reply(message, self.i18n.t("bot.wgauth_disabled", lang=lang))
            return

        read_target_uid = mentioned_user_id or user_id
        is_self_query = mentioned_user_id in (None, user_id)

        resolved = await self._resolve_target_account(rest, read_target_uid, lang)
        if isinstance(resolved, str):
            # If caller has a WG auth without a manual default binding, use it on bare self-query
            if is_self_query and not rest and self.wg_auth is not None:
                auths = self.wg_auth.repo.list_for_owner(user_id)
                if auths:
                    resolved = (auths[0].realm, auths[0].wg_account_id, auths[0].nickname)
                else:
                    await self._safe_reply(message, resolved)
                    return
            else:
                await self._safe_reply(message, resolved)
                return

        realm, aid, nick = resolved
        # Strict caller-only privacy gate: allow private port ONLY when caller owns the WG auth for (realm, aid)
        caller_owns_target = bool(
            is_self_query
            and self.wg_auth is not None
            and self.wg_auth.repo.get_for_owner(user_id, realm, aid) is not None
        )
        clan_tag: str | None = None
        try:
            clan = await self.wg.get_account_clan(realm, aid)
            if isinstance(clan, dict) and clan.get("tag"):
                clan_tag = str(clan["tag"])
        except WGApiError:
            clan_tag = None

        snapshot = await self.festive.build_snapshot(
            realm=realm,
            account_id=aid,
            nickname=nick,
            clan_tag=clan_tag,
            caller_owner_key=user_id if caller_owns_target else None,
            caller_fallback_owner_key=None,
            allow_private=caller_owns_target,
            include_wallet=False,  # NEVER render private wallet values on Discord cards
        )

        target_info = snapshot.get("target") or {}
        if target_info.get("mode") != "authorized" and target_info.get("hidden_profile"):
            await self._safe_reply(
                message,
                self.i18n.t("bot.hidden_profile", lang=lang, nickname=_sanitize_echo(nick)),
            )
            return

        if is_santa:
            img = await self.renderer.render_santa_pool_card(snapshot, lang=lang)
            await self._send_image_reply(message, img, f"santa_{realm}_{aid}")
        else:
            img = await self.renderer.render_snowflake_card(snapshot, lang=lang)
            await self._send_image_reply(message, img, f"snow_{realm}_{aid}")
