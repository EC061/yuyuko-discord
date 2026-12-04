"""Authentication, Discord OAuth2 PKCE/loopback, SMTP verification/reset, linking, and admin routes."""

from __future__ import annotations

import html
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from wows_bot.api.app import (
    ApiContainer,
    get_admin_account,
    get_approved_account_with_session,
    get_client_ip,
    get_container,
    get_current_account,
)
from wows_bot.db.accounts_repo import AccountAuthError, AccountConflictError, AppAccount
from wows_bot.version import get_backend_version

router = APIRouter(tags=["auth"])


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(default="", max_length=64)
    invite_code: str | None = Field(default=None, max_length=64)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    device_name: str = Field(default="Windows Desktop", max_length=100)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=256)
    device_name: str = Field(default="", max_length=100)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=256)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class ResendVerifyRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=10, max_length=128)


class DiscordStartRequest(BaseModel):
    purpose: str = Field(default="login", pattern="^(login|link)$")
    code_challenge: str = Field(min_length=32, max_length=128)
    local_redirect_port: int = Field(ge=1024, le=65535)


class DiscordExchangeRequest(BaseModel):
    exchange_code: str = Field(min_length=16, max_length=256)
    state: str = Field(min_length=16, max_length=256)
    code_verifier: str = Field(min_length=32, max_length=128)
    device_name: str = Field(default="Windows Desktop", max_length=100)


class AddEmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)


class AdminApprovalRequest(BaseModel):
    approved: bool = True


class AdminActiveRequest(BaseModel):
    active: bool = True


class AdminInviteRequest(BaseModel):
    max_uses: int = Field(default=5, ge=1, le=100)
    ttl_hours: int | None = Field(default=168, ge=1, le=24 * 365)


@router.get("/meta")
async def server_meta(container: ApiContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "name": "水表警察 / WoWS Stats Police",
        "version": get_backend_version(),
        "api_version": 1,
        "registration_mode": container.settings.registration_mode,
        "discord_oauth_enabled": container.settings.discord_oauth_configured,
        "wg_openid_enabled": bool(container.wg_auth is not None and container.wg_auth.enabled),
        "smtp_enabled": container.auth.mailer.is_enabled,
        "supported_realms": ["na", "eu", "asia"],
        "internal_notice": (
            "Default server is for internal guild use only. External users should deploy their own backend via docker-compose.yml."
            if container.settings.registration_mode == "guild_or_invite"
            else ""
        ),
    }


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"reg:ip:{ip}", limit=8, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        return await container.auth.register_email(
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            invite_code=body.invite_code,
        )
    except AccountConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (AccountAuthError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/login")
async def login(
    body: LoginRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"login:ip:{ip}", limit=25, window_seconds=300):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        return await container.auth.login_email(
            email=body.email,
            password=body.password,
            device_name=body.device_name,
        )
    except AccountAuthError as exc:
        msg = str(exc)
        if msg == "too_many_failed_attempts":
            raise HTTPException(status_code=429, detail=msg) from exc
        code = (
            status.HTTP_403_FORBIDDEN
            if msg in ("email_not_verified", "account_disabled")
            else status.HTTP_401_UNAUTHORIZED
        )
        raise HTTPException(status_code=code, detail=msg) from exc


@router.post("/auth/refresh")
async def refresh(
    body: RefreshRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"refresh:ip:{ip}", limit=60, window_seconds=300):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        return container.auth.refresh_tokens(body.refresh_token, device_name=body.device_name)
    except AccountAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/auth/logout")
async def logout(
    body: LogoutRequest,
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    revoked = container.accounts.revoke_refresh_token(body.refresh_token)
    if revoked is not None:
        acc_id, fam_id = revoked
        container.events.publish_to_account(
            acc_id, {"type": "session.revoked", "family_id": fam_id}
        )
    return {"ok": True}


@router.post("/auth/logout-all")
async def logout_all(
    account: AppAccount = Depends(get_current_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    container.accounts.revoke_all_sessions(account.id)
    container.events.publish_to_account(account.id, {"type": "account.revoked"})
    return {"ok": True}


@router.get("/auth/verify-email", response_class=HTMLResponse)
async def verify_email_confirm_page(
    token: str = Query(min_length=16, max_length=256),
) -> HTMLResponse:
    """Non-mutating GET page so mail scanners prefetching the URL never consume the token."""
    escaped = html.escape(token, quote=True)
    return HTMLResponse(
        f"<!doctype html><html><body style='font-family:sans-serif;padding:48px;max-width:480px;margin:auto'>"
        f"<h2>Verify Email / 验证邮箱</h2>"
        f"<p>Click the button below to confirm your email address for WoWS Stats Police.</p>"
        f"<form method='POST' action='/api/v1/auth/verify-email/form'>"
        f"<input type='hidden' name='token' value='{escaped}'/>"
        f"<button type='submit' style='padding:10px 20px;background:#2563eb;color:#fff;border:none;border-radius:8px;font-weight:bold;cursor:pointer'>"
        f"Confirm Verification / 确认验证</button></form></body></html>"
    )


@router.post("/auth/verify-email/form", response_class=HTMLResponse)
async def verify_email_form_submit(
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> HTMLResponse:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"verify:ip:{ip}", limit=15, window_seconds=900):
        return HTMLResponse("<html><body><h2>Too many requests.</h2></body></html>", status_code=429)
    max_form_bytes = 4096
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_form_bytes:
                return HTMLResponse("<html><body><h2>Request too large.</h2></body></html>", status_code=413)
        except ValueError:
            return HTMLResponse("<html><body><h2>Invalid request.</h2></body></html>", status_code=400)
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > max_form_bytes:
            return HTMLResponse("<html><body><h2>Request too large.</h2></body></html>", status_code=413)
        buf.extend(chunk)
    raw_body = bytes(buf)
    parsed = parse_qs(raw_body.decode("utf-8", errors="ignore"), keep_blank_values=False)
    token = (parsed.get("token") or [""])[0].strip()
    if not (16 <= len(token) <= 256) or not container.auth.verify_email_token(token):
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:40px'><h2>Verification link invalid or expired.</h2></body></html>",
            status_code=400,
        )
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;padding:40px'><h2>Email verified!</h2><p>You can now sign in to the WoWS Stats Police desktop client.</p></body></html>"
    )


@router.post("/auth/verify-email")
async def verify_email_post(
    body: VerifyEmailRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"verify:ip:{ip}", limit=15, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    if not container.auth.verify_email_token(body.token):
        raise HTTPException(status_code=400, detail="invalid_or_expired_token")
    return {"verified": True}


@router.post("/auth/verify-email/resend")
async def verify_email_resend(
    body: ResendVerifyRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"resend:ip:{ip}", limit=6, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    await container.auth.resend_verification_email(body.email)
    return {"ok": True}


@router.post("/auth/password-reset/request")
async def password_reset_request(
    body: PasswordResetRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"pwreset:ip:{ip}", limit=6, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    await container.auth.request_password_reset(body.email)
    return {"ok": True}


@router.post("/auth/password-reset/confirm")
async def password_reset_confirm(
    body: PasswordResetConfirmRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"pwconfirm:ip:{ip}", limit=10, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        reset_acc_id = await container.auth.confirm_password_reset(
            raw_token=body.token, new_password=body.new_password
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not reset_acc_id:
        raise HTTPException(status_code=400, detail="invalid_or_expired_token")
    container.events.publish_to_account(reset_acc_id, {"type": "account.revoked"})
    return {"ok": True}


@router.post("/auth/discord/start")
async def discord_oauth_start(
    body: DiscordStartRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, str]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"oauth_start:ip:{ip}", limit=20, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    app_account_id: str | None = None
    if body.purpose == "link":
        auth_header = request.headers.get("authorization")
        account = get_current_account(auth_header, container)
        app_account_id = account.id
    try:
        return container.auth.start_discord_oauth(
            purpose=body.purpose,
            code_challenge=body.code_challenge,
            local_redirect_port=body.local_redirect_port,
            app_account_id=app_account_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auth/discord/callback")
async def discord_oauth_callback(
    request: Request,
    code: str | None = Query(default=None, min_length=4, max_length=256),
    error: str | None = Query(default=None, max_length=128),
    state: str = Query(min_length=8, max_length=256),
    container: ApiContainer = Depends(get_container),
) -> RedirectResponse:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"oauth_cb:ip:{ip}", limit=30, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        redirect_url = await container.auth.handle_discord_callback(
            code=code, state=state, error=error
        )
        return RedirectResponse(url=redirect_url, status_code=302)
    except AccountAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/discord/exchange")
async def discord_oauth_exchange(
    body: DiscordExchangeRequest,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"oauth_ex:ip:{ip}", limit=20, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    caller_account_id: str | None = None
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.startswith("Bearer "):
        caller_account_id = get_current_account(auth_header, container).id
    try:
        return container.auth.exchange_discord_code(
            exchange_code=body.exchange_code,
            state=body.state,
            code_verifier=body.code_verifier,
            caller_account_id=caller_account_id,
            device_name=body.device_name,
        )
    except AccountConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AccountAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/auth/add-email")
async def add_email(
    body: AddEmailRequest,
    request: Request,
    account: AppAccount = Depends(get_current_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"add_email:ip:{ip}", limit=5, window_seconds=900):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    if not container.auth.rate_limiter.allow(f"add_email:acc:{account.id}", limit=3, window_seconds=3600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    try:
        result = await container.auth.add_email_to_account(
            account, email=body.email, password=body.password
        )
    except AccountConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    container.events.publish_to_account(account.id, {"type": "account.revoked"})
    return result


@router.post("/auth/unlink-discord")
async def unlink_discord(
    account: AppAccount = Depends(get_current_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        updated = container.accounts.unlink_discord_account(account.id)
        container.events.publish_to_account(account.id, {"type": "account.revoked"})
        return {"account": container.auth.public_account_dict(updated)}
    except AccountConflictError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auth/me")
async def auth_me(
    account: AppAccount = Depends(get_current_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    owner_id = account.binding_owner_id
    bindings = container.repo.list_bindings(owner_id)
    lang = container.repo.resolve_language(
        user_id=owner_id,
        fallback=container.settings.default_language,
    )
    fallback_owner = f"app:{account.id}" if account.discord_user_id else None
    pref_currency = "USD"
    pref_currency_updated_at = 0
    if container.wg_auth is not None:
        pref_currency, pref_currency_updated_at = container.wg_auth.repo.get_preferred_currency(
            owner_id, fallback_owner_key=fallback_owner
        )
    return {
        "account": container.auth.public_account_dict(account),
        "language": lang,
        "preferred_currency": pref_currency,
        "preferred_currency_updated_at": pref_currency_updated_at,
        "bindings": [
            {
                "id": b.id,
                "realm": b.realm,
                "account_id": b.account_id,
                "nickname": b.nickname,
                "is_default": b.is_default,
            }
            for b in bindings
        ],
    }


@router.post("/ws/ticket")
async def create_ws_ticket(
    pair: tuple[AppAccount, str | None] = Depends(get_approved_account_with_session),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    account, family_id = pair
    if not container.auth.rate_limiter.allow(f"ws_ticket:{account.id}", limit=30, window_seconds=300):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    ticket = container.auth.issue_ws_ticket(account.id, family_id=family_id)
    return {"ticket": ticket, "expires_in": 45}


# ------------------------------------------------------------------
# Admin Endpoints (Users, Auth Inspection, Sessions, Invites, Audit)
# ------------------------------------------------------------------
def _enrich_admin_account(
    acc: AppAccount,
    container: ApiContainer,
    bindings_by_owner: dict[str, list[dict[str, Any]]],
    sessions_by_account: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    base = container.auth.public_account_dict(acc)
    auth_methods: list[str] = []
    if acc.discord_user_id:
        auth_methods.append("discord")
    if acc.email and acc.password_hash:
        auth_methods.append("email")
    sessions = sessions_by_account.get(acc.id, [])
    return {
        **base,
        "auth_methods": auth_methods,
        "bindings": bindings_by_owner.get(acc.binding_owner_id, []),
        "active_sessions": sessions,
        "active_sessions_count": len(sessions),
    }


def _guard_admin_target(
    target: AppAccount | None,
    admin: AppAccount,
    container: ApiContainer,
    *,
    allow_self: bool = False,
) -> AppAccount:
    if target is None:
        raise HTTPException(status_code=404, detail="account_not_found")
    if target.id == admin.id and not allow_self:
        raise HTTPException(status_code=403, detail="cannot_modify_self")
    if target.id != admin.id and container.auth.is_effective_admin(target):
        raise HTTPException(status_code=403, detail="cannot_modify_admin")
    return target


@router.get("/admin/accounts")
async def admin_list_accounts(
    pending_only: bool = Query(default=False),
    search: str = Query(default="", max_length=128),
    status_filter: str = Query(default="all", alias="status", pattern="^(all|pending|approved|banned)$"),
    auth_type: str = Query(default="all", pattern="^(all|discord|email)$"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    account_id: str | None = Query(default=None, min_length=1, max_length=64),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    # `stats` stay global (header cards); only the listed rows follow the filters.
    accs, total, stats = container.accounts.list_accounts_admin(
        account_id=account_id,
        search=search,
        status=status_filter,
        auth_type=auth_type,
        pending_only=pending_only,
        limit=limit,
        offset=offset,
    )
    bindings_by_owner = container.accounts.get_bindings_for_owners([a.binding_owner_id for a in accs])
    sessions_by_account = container.accounts.get_active_sessions_for_accounts([a.id for a in accs])
    return {
        "accounts": [
            _enrich_admin_account(a, container, bindings_by_owner, sessions_by_account) for a in accs
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "stats": {
            **stats,
            "registration_mode": container.settings.registration_mode,
        },
    }


@router.post("/admin/accounts/{account_id}/approve")
async def admin_set_approval(
    account_id: str,
    body: AdminApprovalRequest,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    target = container.accounts.get_account_by_id(account_id)
    _guard_admin_target(target, admin, container, allow_self=False)
    updated = container.accounts.set_account_approval(
        account_id, approved=body.approved, admin_actor=admin.id
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="account_not_found")
    if not body.approved:
        container.events.publish_to_account(account_id, {"type": "account.revoked"})
    return {"account": container.auth.public_account_dict(updated)}


@router.post("/admin/accounts/{account_id}/active")
async def admin_set_active(
    account_id: str,
    body: AdminActiveRequest,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    target = container.accounts.get_account_by_id(account_id)
    _guard_admin_target(target, admin, container, allow_self=False)
    updated = container.accounts.set_account_active(
        account_id, active=body.active, admin_actor=admin.id
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="account_not_found")
    if not body.active:
        container.events.publish_to_account(account_id, {"type": "account.revoked"})
    return {"account": container.auth.public_account_dict(updated)}


@router.post("/admin/accounts/{account_id}/revoke-sessions")
async def admin_revoke_all_sessions(
    account_id: str,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    target = container.accounts.get_account_by_id(account_id)
    _guard_admin_target(target, admin, container, allow_self=True)
    ok = container.accounts.revoke_all_sessions(account_id, admin_actor=admin.id)
    if not ok:
        raise HTTPException(status_code=404, detail="account_not_found")
    container.events.publish_to_account(account_id, {"type": "account.revoked"})
    return {"ok": True}


@router.delete("/admin/accounts/{account_id}/sessions/{family_id}")
async def admin_revoke_single_session(
    account_id: str,
    family_id: str,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    target = container.accounts.get_account_by_id(account_id)
    _guard_admin_target(target, admin, container, allow_self=True)
    revoked_fam = container.accounts.revoke_session_family(
        account_id, family_id, admin_actor=admin.id
    )
    if revoked_fam is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    container.events.publish_to_account(
        account_id, {"type": "session.revoked", "family_id": revoked_fam}
    )
    return {"ok": True, "family_id": revoked_fam}


@router.delete("/admin/accounts/{account_id}")
async def admin_delete_account(
    account_id: str,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    target = container.accounts.get_account_by_id(account_id)
    _guard_admin_target(target, admin, container, allow_self=False)
    snapshot = container.accounts.delete_account_admin(account_id, admin_actor=admin.id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="account_not_found")
    container.events.publish_to_account(account_id, {"type": "account.revoked"})
    return {"deleted": True, "account_id": account_id}


@router.post("/admin/invites")
async def admin_create_invite(
    body: AdminInviteRequest,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    inv = container.accounts.create_invite_code(
        admin_id=admin.id, max_uses=body.max_uses, ttl_hours=body.ttl_hours
    )
    return {"invite": inv}


@router.get("/admin/invites")
async def admin_list_invites(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"invites": container.accounts.list_invite_codes(limit=limit, offset=offset)}


@router.post("/admin/invites/{code}/revoke")
async def admin_revoke_invite(
    code: str,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    inv = container.accounts.revoke_invite_code(code, admin_actor=admin.id)
    if inv is None:
        raise HTTPException(status_code=404, detail="invite_not_found")
    return {"invite": inv}


@router.delete("/admin/invites/{code}")
async def admin_delete_invite(
    code: str,
    admin: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    deleted = container.accounts.delete_invite_code(code, admin_actor=admin.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="invite_not_found")
    return {"deleted": True, "code": code}


@router.get("/admin/audit")
async def admin_list_audit(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    account_id: str | None = Query(default=None, min_length=1, max_length=64),
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    return {
        "logs": container.accounts.list_audit_logs(
            limit=limit, offset=offset, account_id=account_id
        )
    }
