"""Wargaming OpenID loopback/Discord authorization, status, keep-alive, and admin routes."""

from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from wows_bot.api.app import (
    ApiContainer,
    get_admin_account,
    get_approved_account,
    get_client_ip,
    get_container,
    get_current_account,
)
from wows_bot.clients.wg_api import PRIORITY_DISCORD
from wows_bot.config import Realm, normalize_realm
from wows_bot.db.accounts_repo import AppAccount
from wows_bot.services.wg_auth import WgAuthError, WgAuthService

router = APIRouter(tags=["wg_auth"])


def _require_wg_auth(container: ApiContainer) -> WgAuthService:
    if container.wg_auth is None or not container.wg_auth.enabled:
        raise HTTPException(status_code=503, detail="wg_openid_disabled")
    return container.wg_auth


def _owner_keys(account: AppAccount) -> tuple[str, str | None]:
    primary = account.binding_owner_id
    fallback = f"app:{account.id}" if account.discord_user_id else None
    return primary, fallback


class WgStartRequest(BaseModel):
    realm: Realm
    code_challenge: str = Field(min_length=32, max_length=128)
    local_redirect_port: int = Field(ge=1024, le=65535)


class WgExchangeRequest(BaseModel):
    exchange_code: str = Field(min_length=16, max_length=256)
    state: str = Field(min_length=16, max_length=256)
    code_verifier: str = Field(min_length=32, max_length=128)
    bind: bool = True
    make_default: bool = False


def _no_store_html(body: str, *, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        body,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.post("/wg-auth/start")
async def wg_auth_start(
    body: WgStartRequest,
    request: Request,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, str]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"wg_start:ip:{ip}", limit=20, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    if not container.auth.rate_limiter.allow(f"wg_start:acc:{account.id}", limit=10, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    svc = _require_wg_auth(container)
    try:
        return await svc.start_desktop_flow(
            app_account_id=account.id,
            owner_key=account.binding_owner_id,
            realm=body.realm,
            code_challenge=body.code_challenge,
            local_redirect_port=body.local_redirect_port,
        )
    except WgAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


@router.get("/wg-auth/callback/{state}")
async def wg_auth_callback(
    state: str,
    request: Request,
    container: ApiContainer = Depends(get_container),
):
    """Receive WG OpenID redirect. Parses query params manually so 422 never echoes access_token."""
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"wg_cb:ip:{ip}", limit=30, window_seconds=600):
        return _no_store_html("<html><body><h2>Too many requests.</h2></body></html>", status_code=429)
    if container.wg_auth is None or not container.wg_auth.enabled:
        return _no_store_html("<html><body><h2>Wargaming OpenID is disabled.</h2></body></html>", status_code=503)

    # Parse query_params manually (never typed Query(...)!)
    raw_params = {k: str(v) for k, v in request.query_params.items()}
    wgflow_cookie = request.cookies.get("wgflow")

    try:
        result = await container.wg_auth.handle_wg_callback(
            state=state,
            raw_params=raw_params,
            wgflow_cookie=wgflow_cookie,
        )
    except WgAuthError as exc:
        return _no_store_html(
            f"<!doctype html><html><body style='font-family:sans-serif;padding:40px;max-width:520px;margin:auto'>"
            f"<h2>Authorization Failed / 授权失败</h2><p>{html.escape(exc.code)}</p>"
            f"<p>Please restart authorization from the app or Discord.</p></body></html>",
            status_code=exc.status_code,
        )

    if result["kind"] == "redirect":
        return RedirectResponse(
            url=result["url"],
            status_code=303,
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            },
        )

    if result["kind"] == "error_html":
        err = html.escape(str(result.get("error") or "auth_failed"))
        extra_hint = (
            "<p>If you opened this inside Discord's in-app browser, copy the link and open it directly in your system browser (Chrome/Safari/Edge), then run <code>wws wgauth</code> again.</p>"
            if "cookie" in err
            else ""
        )
        return _no_store_html(
            f"<!doctype html><html><body style='font-family:sans-serif;padding:40px;max-width:540px;margin:auto'>"
            f"<h2>Authorization Error / 授权失败</h2><p>Code: <code>{err}</code></p>{extra_hint}</body></html>",
            status_code=400,
        )

    # Anti-phishing H1: require the same Discord user to confirm in Discord via `wws wgauth confirm <CODE>`
    cc = html.escape(str(result["confirm_code"]))
    wg_nick = html.escape(str(result["wg_nickname"]))
    realm_u = html.escape(str(result["realm"]).upper())
    d_user = html.escape(str(result["discord_username"] or result["discord_user_id"]))
    d_id = html.escape(str(result["discord_user_id"]))

    resp = _no_store_html(
        f"<!doctype html><html><body style='font-family:sans-serif;padding:36px;max-width:560px;margin:auto;line-height:1.55'>"
        f"<h2>Almost Done — Confirm in Discord / 最后一步：在 Discord 确认</h2>"
        f"<div style='padding:14px;border:1px solid #2563eb;border-radius:10px;background:#eff6ff;margin:16px 0'>"
        f"<p><strong>WoWS Account / 战舰世界账号:</strong> <strong>{wg_nick} ({realm_u})</strong></p>"
        f"<p><strong>Discord User / Discord 用户:</strong> <strong>@{d_user}</strong> (ID: <code>{d_id}</code>)</p>"
        f"<p style='font-size:15px'>Send this command in Discord (DM or bot channel) within 5 minutes / 请在 5 分钟内在 Discord（私信或机器人频道）发送：</p>"
        f"<pre style='padding:12px;background:#0f172a;color:#f8fafc;border-radius:8px;font-size:16px;font-weight:bold'>wws wgauth confirm {cc}</pre>"
        f"</div>"
        f"<p style='color:#475569;font-size:13px'><strong>Security Note / 安全提示:</strong> Never share this code with anyone else. Once confirmed, the server retains encrypted read-only port access with automatic keep-alive until you run <code>wws wgauth revoke</code>.<br/>请勿将此确认码发给他人。确认后服务器将加密保存只读港口访问权限并自动续期，可随时通过 <code>wws wgauth revoke</code> 撤销。</p>"
        f"</body></html>"
    )
    resp.delete_cookie("wgflow", path="/api/v1/wg-auth")
    return resp


@router.post("/wg-auth/exchange")
async def wg_auth_exchange(
    body: WgExchangeRequest,
    request: Request,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"wg_ex:ip:{ip}", limit=20, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    svc = _require_wg_auth(container)
    try:
        return await svc.exchange_desktop_code(
            exchange_code=body.exchange_code,
            state=body.state,
            code_verifier=body.code_verifier,
            caller_app_account_id=account.id,
            caller_owner_key=account.binding_owner_id,
            bind=body.bind,
            make_default=body.make_default,
        )
    except WgAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc


@router.get("/wg-auth/discord/{ticket}", response_class=HTMLResponse)
async def wg_auth_discord_landing(
    ticket: str,
    request: Request,
    container: ApiContainer = Depends(get_container),
) -> HTMLResponse:
    """Non-mutating landing page so Discord link unfurlers never consume the ticket."""
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"wg_dtk:ip:{ip}", limit=30, window_seconds=600):
        return _no_store_html("<html><body><h2>Too many requests.</h2></body></html>", status_code=429)
    if container.wg_auth is None or not container.wg_auth.enabled:
        return _no_store_html("<html><body><h2>Wargaming OpenID is disabled.</h2></body></html>", status_code=503)
    tk = container.wg_auth.peek_discord_ticket(ticket)
    if tk is None:
        return _no_store_html(
            "<!doctype html><html><body style='font-family:sans-serif;padding:40px'><h2>Link invalid or expired / 链接已失效</h2><p>Run <code>wws wgauth</code> again in Discord.</p></body></html>",
            status_code=400,
        )
    esc_t = html.escape(ticket, quote=True)
    d_user = html.escape(tk.discord_username or tk.discord_user_id)
    d_id = html.escape(tk.discord_user_id)
    realm_u = html.escape(tk.realm.upper())
    return _no_store_html(
        f"<!doctype html><html><body style='font-family:sans-serif;padding:36px;max-width:540px;margin:auto;line-height:1.55'>"
        f"<h2>Authorize WoWS Port / 授权战舰世界港口</h2>"
        f"<p>Discord account / 账号: <strong>@{d_user}</strong> (ID: <code>{d_id}</code>) · Realm / 服务器: <strong>{realm_u}</strong></p>"
        f"<p style='color:#475569;font-size:13px'>Read-only access to your in-port ships and balances. After signing in with Wargaming, you will receive a one-time code to confirm inside Discord (<code>wws wgauth confirm &lt;CODE&gt;</code>).</p>"
        f"<form method='POST' action='/api/v1/wg-auth/discord/{esc_t}/go' onsubmit=\"this.querySelector('button').disabled=true\">"
        f"<button type='submit' style='padding:10px 22px;background:#2563eb;color:#fff;border:none;border-radius:8px;font-weight:bold;cursor:pointer'>"
        f"Continue to Wargaming Login / 前往官方登录</button></form></body></html>"
    )


@router.post("/wg-auth/discord/{ticket}/go")
async def wg_auth_discord_go(
    ticket: str,
    request: Request,
    container: ApiContainer = Depends(get_container),
):
    ip = get_client_ip(request)
    if not container.auth.rate_limiter.allow(f"wg_dgo:ip:{ip}", limit=30, window_seconds=600):
        return _no_store_html("<html><body><h2>Too many requests.</h2></body></html>", status_code=429)
    if container.wg_auth is None or not container.wg_auth.enabled:
        return _no_store_html("<html><body><h2>Wargaming OpenID is disabled.</h2></body></html>", status_code=503)
    try:
        authorize_url, raw_cookie = await container.wg_auth.start_discord_from_ticket(ticket)
    except WgAuthError as exc:
        esc_code = html.escape(exc.code)
        esc_t = html.escape(ticket, quote=True)
        if exc.status_code >= 500:
            return _no_store_html(
                f"<!doctype html><html><body style='font-family:sans-serif;padding:40px;max-width:540px;margin:auto'>"
                f"<h2>Wargaming Login Temporarily Unavailable / Wargaming 登录服务暂时不可用</h2>"
                f"<p>Code: <code>{esc_code}</code></p>"
                f"<p><a href='/api/v1/wg-auth/discord/{esc_t}'>Try again / 返回重试</a></p></body></html>",
                status_code=exc.status_code,
            )
        if exc.status_code == 409:
            return _no_store_html(
                f"<!doctype html><html><body style='font-family:sans-serif;padding:40px;max-width:540px;margin:auto'>"
                f"<h2>Request Already In Progress / 正在跳转，请稍候</h2>"
                f"<p>Code: <code>{esc_code}</code></p></body></html>",
                status_code=409,
            )
        return _no_store_html(
            f"<!doctype html><html><body style='font-family:sans-serif;padding:40px'><h2>Link expired / 链接已失效</h2><p>{esc_code}</p></body></html>",
            status_code=exc.status_code,
        )
    resp = RedirectResponse(
        url=authorize_url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    is_https = container.settings.resolved_wg_redirect_base.startswith("https://")
    resp.set_cookie(
        key="wgflow",
        value=raw_cookie,
        max_age=600,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/api/v1/wg-auth",
    )
    return resp


@router.get("/wg-auth/accounts")
async def wg_auth_list(
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    if container.wg_auth is None:
        return {"enabled": False, "accounts": []}
    primary, fallback = _owner_keys(account)
    rows = container.wg_auth.repo.list_for_owner(primary, fallback_owner_key=fallback)
    bindings = {(b.realm, b.account_id) for b in container.repo.list_bindings(primary)}
    out = []
    for row in rows:
        snap = container.wg_auth.repo.get_snapshot(row.realm, row.wg_account_id)
        out.append(
            container.wg_auth.serialize_authorization(
                row,
                snapshot_fetched_at=snap.fetched_at if (snap and snap.authorization_id == row.id) else None,
                verified_binding=(row.realm, row.wg_account_id) in bindings,
            )
        )
    return {"enabled": container.wg_auth.enabled, "accounts": out}


@router.delete("/wg-auth/accounts/{realm}/{wg_account_id}")
async def wg_auth_revoke(
    realm: str,
    wg_account_id: int,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    if not container.auth.rate_limiter.allow(f"wg_rev:acc:{account.id}", limit=10, window_seconds=600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    norm = normalize_realm(realm)
    if norm is None:
        raise HTTPException(status_code=400, detail="invalid_realm")
    svc = _require_wg_auth(container)
    primary, fallback = _owner_keys(account)
    try:
        await svc.revoke_authorization(
            owner_key=primary,
            fallback_owner_key=fallback,
            realm=norm,
            wg_account_id=wg_account_id,
            audit_actor_id=account.id,
        )
    except WgAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    return {"revoked": True}


@router.post("/wg-auth/accounts/{realm}/{wg_account_id}/prolong")
async def wg_auth_manual_prolong(
    realm: str,
    wg_account_id: int,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    if not container.auth.rate_limiter.allow(f"wg_prl:acc:{account.id}", limit=3, window_seconds=3600):
        raise HTTPException(status_code=429, detail="rate_limit_exceeded")
    norm = normalize_realm(realm)
    if norm is None:
        raise HTTPException(status_code=400, detail="invalid_realm")
    svc = _require_wg_auth(container)
    primary, fallback = _owner_keys(account)
    row = svc.repo.get_for_owner(primary, norm, wg_account_id, fallback_owner_key=fallback)
    if row is None:
        raise HTTPException(status_code=404, detail="wg_authorization_not_found")
    if row.origin != container.settings.wg_auth_origin:
        raise HTTPException(status_code=403, detail="cross_origin_mutation_forbidden")
    outcome, err_code = await svc.prolong_single(row, priority=PRIORITY_DISCORD)
    updated = svc.repo.get_by_id(row.id) or row
    snap = svc.repo.get_snapshot(updated.realm, updated.wg_account_id)
    return {
        "outcome": outcome,
        "error_code": err_code,
        "authorization": svc.serialize_authorization(
            updated,
            snapshot_fetched_at=snap.fetched_at if (snap and snap.authorization_id == updated.id) else None,
        ),
    }


@router.get("/admin/wg-auth")
async def admin_wg_auth_summary(
    _: AppAccount = Depends(get_admin_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    """Admin status summary: counts by origin/status/kid and failure counters. Never tokens or wallets."""
    if container.wg_auth is None:
        return {"enabled": False, "origin": container.settings.wg_auth_origin, "summary": {}}
    return {
        "enabled": container.wg_auth.enabled,
        "origin": container.settings.wg_auth_origin,
        "maintenance_enabled": container.settings.resolved_wg_auth_maintenance_enabled,
        "primary_kid": container.wg_auth.cipher.primary_kid if container.wg_auth.cipher else None,
        "summary": container.wg_auth.repo.admin_summary(),
    }


# Keep get_current_account imported for consistency with sibling routers
_ = get_current_account
