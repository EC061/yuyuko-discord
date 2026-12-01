use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use rand::Rng;
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::Mutex;
use url::Url;

/// OS Credential Manager / DPAPI service name (overridden via WOWS_KEYRING_SERVICE for side-by-side Dev installs).
const KEYRING_SERVICE: &str = match option_env!("WOWS_KEYRING_SERVICE") {
    Some(v) => v,
    None => "com.ec061.wowsstatspolice",
};
const KEYRING_REFRESH_USER: &str = "refresh_token";
const KEYRING_SERVER_USER: &str = "server_url";

/// Default server URL (injected via WOWS_DEFAULT_SERVER_URL at release build time or overridden in UI).
pub const DEFAULT_SERVER_URL: &str = match option_env!("WOWS_DEFAULT_SERVER_URL") {
    Some(v) => v,
    None => "http://127.0.0.1:8080",
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ApiResponseEnvelope {
    pub status: u16,
    pub ok: bool,
    pub body: Value,
}

#[derive(Default)]
struct TokenInner {
    access_token: Option<String>,
    refresh_token: Option<String>,
    server_url: String,
    generation: u64,
}

/// Owns access & refresh tokens natively inside Rust (OS Credential Manager / DPAPI),
/// pins session generation & origin against logout/server-switch races, disables HTTP redirects
/// on credentialed calls, and serializes refresh-token rotations behind an async mutex.
pub struct AuthVault {
    http: Client,
    state: Arc<Mutex<TokenInner>>,
    refresh_lock: Arc<Mutex<()>>,
}

impl AuthVault {
    pub fn new() -> Self {
        let saved_url = read_keyring(KEYRING_SERVER_USER)
            .filter(|s| is_valid_server_url(s))
            .unwrap_or_else(|| DEFAULT_SERVER_URL.to_string());
        let saved_refresh = read_keyring(KEYRING_REFRESH_USER);

        Self {
            http: Client::builder()
                .timeout(std::time::Duration::from_secs(20))
                .connect_timeout(std::time::Duration::from_secs(8))
                // Drop idle pooled connections before the server/proxy silently closes them,
                // which otherwise surfaces as "error sending request" on the next call.
                .pool_idle_timeout(std::time::Duration::from_secs(20))
                .tcp_keepalive(std::time::Duration::from_secs(30))
                .redirect(reqwest::redirect::Policy::none())
                .build()
                .expect("reqwest client build"),
            state: Arc::new(Mutex::new(TokenInner {
                access_token: None,
                refresh_token: saved_refresh,
                server_url: saved_url,
                generation: 1,
            })),
            refresh_lock: Arc::new(Mutex::new(())),
        }
    }

    pub async fn get_server_url(&self) -> String {
        self.state.lock().await.server_url.clone()
    }

    pub async fn set_server_url(&self, raw_url: &str) -> Result<String, String> {
        let trimmed = raw_url.trim().trim_end_matches('/').to_string();
        if !is_valid_server_url(&trimmed) {
            return Err("Server URL must be a clean https:// origin (or http://127.0.0.1 / http://localhost for local dev)".to_string());
        }
        let old_to_revoke = {
            let mut g = self.state.lock().await;
            if g.server_url == trimmed {
                return Ok(trimmed);
            }
            let old_pair = g.refresh_token.take().map(|rt| (g.server_url.clone(), rt));
            g.server_url = trimmed.clone();
            g.access_token = None;
            g.generation = g.generation.wrapping_add(1);
            let _ = delete_keyring(KEYRING_REFRESH_USER);
            let _ = write_keyring(KEYRING_SERVER_USER, &trimmed);
            old_pair
        };

        if let Some((old_base, rt)) = old_to_revoke {
            let _ = self
                .http
                .post(format!("{old_base}/api/v1/auth/logout"))
                .json(&json!({ "refresh_token": rt }))
                .send()
                .await;
        }
        Ok(trimmed)
    }

    async fn store_tokens_if_gen(&self, expected_gen: u64, access: String, refresh: String) -> bool {
        let mut g = self.state.lock().await;
        if g.generation != expected_gen {
            return false;
        }
        g.access_token = Some(access);
        g.refresh_token = Some(refresh.clone());
        let _ = write_keyring(KEYRING_REFRESH_USER, &refresh);
        true
    }

    pub async fn clear_tokens(&self) {
        let old_pair = {
            let mut g = self.state.lock().await;
            g.access_token = None;
            g.generation = g.generation.wrapping_add(1);
            g.refresh_token.take().map(|rt| (g.server_url.clone(), rt))
        };
        let _ = delete_keyring(KEYRING_REFRESH_USER);

        if let Some((base, rt)) = old_pair {
            let _ = self
                .http
                .post(format!("{base}/api/v1/auth/logout"))
                .json(&json!({ "refresh_token": rt }))
                .send()
                .await;
        }
    }

    pub async fn restore_session(&self) -> Result<Option<Value>, String> {
        let has_refresh = self.state.lock().await.refresh_token.is_some();
        if !has_refresh {
            return Ok(None);
        }
        match self.refresh_serialized(None).await {
            Ok(data) => Ok(Some(data)),
            Err(_) => Ok(None),
        }
    }

    /// Serialized single-flight refresh rotation pinned to session generation & origin.
    async fn refresh_serialized(&self, failed_access: Option<&str>) -> Result<Value, String> {
        let _guard = self.refresh_lock.lock().await;

        let (base, refresh_tok, snap_gen) = {
            let g = self.state.lock().await;
            if let (Some(failed), Some(current)) = (failed_access, g.access_token.as_deref()) {
                if current != failed {
                    return Ok(json!({ "refreshed": true }));
                }
            }
            (g.server_url.clone(), g.refresh_token.clone(), g.generation)
        };
        let Some(rt) = refresh_tok else {
            return Err("no_refresh_token".to_string());
        };

        let resp = self
            .http
            .post(format!("{base}/api/v1/auth/refresh"))
            .json(&json!({ "refresh_token": rt, "device_name": "Windows Desktop" }))
            .send()
            .await
            .map_err(|e| format!("Refresh network error: {e}"))?;

        let resp_status = resp.status().as_u16();
        if !resp.status().is_success() {
            // Only clear stored session tokens when the server explicitly rejects auth (401/403).
            // Transient proxy/server errors (5xx/429) must never wipe the user's refresh token.
            if resp_status == 401 || resp_status == 403 {
                let mut g = self.state.lock().await;
                if g.generation == snap_gen {
                    g.access_token = None;
                    g.refresh_token = None;
                    let _ = delete_keyring(KEYRING_REFRESH_USER);
                }
            }
            return Err(format!("Session refresh failed ({resp_status})"));
        }

        let payload: Value = resp
            .json()
            .await
            .map_err(|e| format!("Invalid refresh JSON: {e}"))?;
        let new_access = payload
            .get("access_token")
            .and_then(|v| v.as_str())
            .ok_or("Missing access_token")?
            .to_string();
        let new_refresh = payload
            .get("refresh_token")
            .and_then(|v| v.as_str())
            .ok_or("Missing refresh_token")?
            .to_string();

        if !self.store_tokens_if_gen(snap_gen, new_access, new_refresh).await {
            return Err("session_changed_during_refresh".to_string());
        }
        Ok(json!({
            "account": payload.get("account").cloned().unwrap_or(Value::Null)
        }))
    }

    pub async fn login_email(&self, email: &str, password: &str) -> Result<ApiResponseEnvelope, String> {
        let (base, snap_gen) = {
            let g = self.state.lock().await;
            (g.server_url.clone(), g.generation)
        };
        let resp = self
            .http
            .post(format!("{base}/api/v1/auth/login"))
            .json(&json!({
                "email": email,
                "password": password,
                "device_name": "Windows Desktop"
            }))
            .send()
            .await
            .map_err(|e| format!("Network error: {e}"))?;

        let status = resp.status().as_u16();
        let ok = resp.status().is_success();
        let mut body: Value = resp.json().await.unwrap_or_else(|_| json!({}));

        if ok {
            if let (Some(at), Some(rt)) = (
                body.get("access_token").and_then(|v| v.as_str()).map(str::to_string),
                body.get("refresh_token").and_then(|v| v.as_str()).map(str::to_string),
            ) {
                let _ = self.store_tokens_if_gen(snap_gen, at, rt).await;
            }
            strip_sensitive_tokens(&mut body);
        }
        Ok(ApiResponseEnvelope { status, ok, body })
    }

    /// Execute an authenticated API request from Rust, transparently handling serialized 401 refresh.
    pub async fn api_request(
        &self,
        method: &str,
        path: &str,
        body: Option<Value>,
        require_auth: bool,
    ) -> Result<ApiResponseEnvelope, String> {
        if !path.starts_with('/') {
            return Err("API path must start with '/'".to_string());
        }

        for attempt in 0..2 {
            let (base, access, snap_gen) = {
                let g = self.state.lock().await;
                (
                    g.server_url.clone(),
                    if require_auth { g.access_token.clone() } else { None },
                    g.generation,
                )
            };
            let url = format!("{base}{path}");

            let mut req = match method.to_ascii_uppercase().as_str() {
                "GET" => self.http.get(&url),
                "POST" => self.http.post(&url),
                "PUT" => self.http.put(&url),
                "DELETE" => self.http.delete(&url),
                other => return Err(format!("Unsupported HTTP method: {other}")),
            };
            if let Some(tok) = access.as_deref() {
                req = req.bearer_auth(tok);
            }
            if let Some(ref b) = body {
                req = req.json(b);
            }

            let is_get = method.eq_ignore_ascii_case("GET");
            let retry = req.try_clone();
            let resp = match req.send().await {
                Ok(r) => r,
                // A stale keep-alive connection or a brief network blip: retry once on a fresh
                // connection. Only when the request never reached the server, or it is a GET.
                Err(e) if !e.is_timeout() && (e.is_connect() || is_get) && retry.is_some() => {
                    tokio::time::sleep(std::time::Duration::from_millis(300)).await;
                    retry
                        .unwrap()
                        .send()
                        .await
                        .map_err(|e| format!("Network error: {e}"))?
                }
                Err(e) => return Err(format!("Network error: {e}")),
            };
            let status = resp.status().as_u16();

            if status == 401 && require_auth && attempt == 0 {
                let current_gen = self.state.lock().await.generation;
                if current_gen == snap_gen && self.refresh_serialized(access.as_deref()).await.is_ok() {
                    continue;
                }
            }

            let ok = resp.status().is_success();
            let mut parsed = resp.json::<Value>().await.unwrap_or_else(|_| json!({}));
            strip_sensitive_tokens(&mut parsed);
            return Ok(ApiResponseEnvelope {
                status,
                ok,
                body: parsed,
            });
        }
        Err("Request retry exhausted".to_string())
    }

    /// RFC 8252 loopback OAuth2 flow for Discord login or linking (zero secrets in desktop binary).
    /// Validates strict `https://discord.com/oauth2/authorize` origin & uses OS ShellExecuteW via
    /// `tauri-plugin-opener` (never `cmd.exe`!). Sends Bearer token on `/exchange` when linking.
    pub async fn run_discord_oauth(&self, purpose: &str) -> Result<Value, String> {
        if purpose != "login" && purpose != "link" {
            return Err("Invalid OAuth purpose".to_string());
        }
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .map_err(|e| format!("Failed to bind local OAuth callback: {e}"))?;
        let port = listener
            .local_addr()
            .map_err(|e| format!("Cannot read loopback port: {e}"))?
            .port();

        let (verifier, challenge) = generate_pkce();
        let snap_gen = self.state.lock().await.generation;

        let start_resp = self
            .api_request(
                "POST",
                "/api/v1/auth/discord/start",
                Some(json!({
                    "purpose": purpose,
                    "code_challenge": challenge,
                    "local_redirect_port": port
                })),
                purpose == "link",
            )
            .await?;

        if !start_resp.ok {
            return Err(format!("Discord OAuth start failed: {}", start_resp.body));
        }
        let authorize_url = start_resp
            .body
            .get("authorize_url")
            .and_then(|v| v.as_str())
            .ok_or("Missing authorize_url")?
            .to_string();
        let expected_state = start_resp
            .body
            .get("state")
            .and_then(|v| v.as_str())
            .ok_or("Missing state")?
            .to_string();

        // Strictly validate official Discord OAuth2 URL before handing to OS opener!
        validate_discord_authorize_url(&authorize_url)?;
        tauri_plugin_opener::open_url(&authorize_url, None::<&str>)
            .map_err(|e| format!("Failed to open browser: {e}"))?;

        let exchange_code = tokio::time::timeout(
            std::time::Duration::from_secs(180),
            wait_for_loopback_callback(listener, &expected_state),
        )
        .await
        .map_err(|_| "Discord login timed out waiting for browser callback".to_string())??;

        let (base, bearer_for_link) = {
            let g = self.state.lock().await;
            if g.generation != snap_gen {
                return Err("Session changed during OAuth flow".to_string());
            }
            (
                g.server_url.clone(),
                if purpose == "link" { g.access_token.clone() } else { None },
            )
        };

        let mut req = self
            .http
            .post(format!("{base}/api/v1/auth/discord/exchange"))
            .json(&json!({
                "exchange_code": exchange_code,
                "state": expected_state,
                "code_verifier": verifier,
                "device_name": "Windows Desktop"
            }));
        if let Some(tok) = bearer_for_link.as_deref() {
            req = req.bearer_auth(tok);
        }

        let ex_resp = req
            .send()
            .await
            .map_err(|e| format!("OAuth exchange network error: {e}"))?;

        if !ex_resp.status().is_success() {
            let detail = ex_resp.text().await.unwrap_or_default();
            return Err(format!("OAuth exchange failed: {detail}"));
        }

        let mut payload: Value = ex_resp
            .json()
            .await
            .map_err(|e| format!("Invalid exchange JSON: {e}"))?;
        if let (Some(at), Some(rt)) = (
            payload.get("access_token").and_then(|v| v.as_str()).map(str::to_string),
            payload.get("refresh_token").and_then(|v| v.as_str()).map(str::to_string),
        ) {
            let _ = self.store_tokens_if_gen(snap_gen, at, rt).await;
        }
        strip_sensitive_tokens(&mut payload);
        Ok(payload)
    }

    /// RFC 8252 loopback flow for Wargaming OpenID read-only port authorization.
    /// Zero WG secrets in desktop binary; WG token is stored encrypted server-side only.
    pub async fn run_wg_openid(&self, realm: &str) -> Result<Value, String> {
        let realm_clean = realm.trim().to_ascii_lowercase();
        if !matches!(realm_clean.as_str(), "na" | "eu" | "asia") {
            return Err("Invalid Wargaming realm".to_string());
        }
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .map_err(|e| format!("Failed to bind local WG auth callback: {e}"))?;
        let port = listener
            .local_addr()
            .map_err(|e| format!("Cannot read loopback port: {e}"))?
            .port();

        let (verifier, challenge) = generate_pkce();
        let (server_url, snap_gen) = {
            let g = self.state.lock().await;
            (g.server_url.clone(), g.generation)
        };

        let start_resp = self
            .api_request(
                "POST",
                "/api/v1/wg-auth/start",
                Some(json!({
                    "realm": realm_clean,
                    "code_challenge": challenge,
                    "local_redirect_port": port
                })),
                true,
            )
            .await?;

        if !start_resp.ok {
            let detail = start_resp
                .body
                .get("detail")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            if detail == "wg_login_init_failed" {
                return Err(
                    "Wargaming login service is temporarily unavailable; please retry in a moment."
                        .to_string(),
                );
            }
            return Err(format!("WG OpenID start failed: {}", start_resp.body));
        }
        let authorize_url = start_resp
            .body
            .get("authorize_url")
            .and_then(|v| v.as_str())
            .ok_or("Missing authorize_url")?
            .to_string();
        let expected_state = start_resp
            .body
            .get("state")
            .and_then(|v| v.as_str())
            .ok_or("Missing state")?
            .to_string();

        validate_wg_login_url(&authorize_url, &realm_clean, &server_url)?;
        tauri_plugin_opener::open_url(&authorize_url, None::<&str>)
            .map_err(|e| format!("Failed to open browser: {e}"))?;

        let exchange_code = tokio::time::timeout(
            std::time::Duration::from_secs(300),
            wait_for_loopback_callback(listener, &expected_state),
        )
        .await
        .map_err(|_| "Wargaming login timed out waiting for browser callback".to_string())??;

        let current_gen = self.state.lock().await.generation;
        if current_gen != snap_gen {
            return Err("Session changed during Wargaming authorization".to_string());
        }

        let ex_resp = self
            .api_request(
                "POST",
                "/api/v1/wg-auth/exchange",
                Some(json!({
                    "exchange_code": exchange_code,
                    "state": expected_state,
                    "code_verifier": verifier,
                    "bind": true,
                    "make_default": false
                })),
                true,
            )
            .await?;

        if !ex_resp.ok {
            return Err(format!("WG OpenID exchange failed: {}", ex_resp.body));
        }
        Ok(ex_resp.body)
    }
}

fn strip_sensitive_tokens(val: &mut Value) {
    if let Some(obj) = val.as_object_mut() {
        obj.remove("access_token");
        obj.remove("refresh_token");
    }
}

fn generate_pkce() -> (String, String) {
    let mut raw = [0u8; 32];
    rand::rng().fill_bytes(&mut raw);
    let verifier = URL_SAFE_NO_PAD.encode(raw);
    let digest = Sha256::digest(verifier.as_bytes());
    let challenge = URL_SAFE_NO_PAD.encode(digest);
    (verifier, challenge)
}

pub fn validate_discord_authorize_url(raw: &str) -> Result<(), String> {
    let parsed = Url::parse(raw).map_err(|_| "Invalid Discord authorize_url".to_string())?;
    if parsed.scheme() != "https"
        || parsed.host_str() != Some("discord.com")
        || parsed.path() != "/oauth2/authorize"
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.port().is_some()
    {
        return Err("Refused non-Discord authorize_url".to_string());
    }
    Ok(())
}

fn percent_decode_utf8(raw: &str) -> Result<String, String> {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            if i + 2 >= bytes.len() {
                return Err("Malformed percent-encoding in WG authorize_url".to_string());
            }
            let hi = (bytes[i + 1] as char)
                .to_digit(16)
                .ok_or_else(|| "Malformed percent-encoding in WG authorize_url".to_string())?;
            let lo = (bytes[i + 2] as char)
                .to_digit(16)
                .ok_or_else(|| "Malformed percent-encoding in WG authorize_url".to_string())?;
            out.push(((hi << 4) | lo) as u8);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8(out).map_err(|_| "Invalid UTF-8 in WG authorize_url".to_string())
}

fn has_unsafe_path_segments(path: &str) -> bool {
    let Ok(decoded) = percent_decode_utf8(path) else {
        return true;
    };
    if decoded.contains('\\') || decoded.bytes().any(|b| b <= 0x20 || b == 0x7F) {
        return true;
    }
    decoded.split('/').any(|seg| seg == "." || seg == "..")
}

fn validate_callback_redirect_uri(raw: &str, expected_server_url: &str) -> Result<(), String> {
    if raw.bytes().any(|b| b <= 0x20 || b == 0x7F) || raw.contains('\\') {
        return Err("Refused malformed redirect_uri".to_string());
    }
    let parsed = Url::parse(raw).map_err(|_| "Invalid redirect_uri".to_string())?;
    let expected = Url::parse(expected_server_url).map_err(|_| "Invalid server_url".to_string())?;
    if !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.fragment().is_some()
        || parsed.scheme() != expected.scheme()
        || parsed.host_str() != expected.host_str()
        || parsed.port_or_known_default() != expected.port_or_known_default()
        || has_unsafe_path_segments(parsed.path())
    {
        return Err("Refused WG authorize_url with unexpected redirect_uri origin".to_string());
    }
    let decoded_path = percent_decode_utf8(parsed.path())?;
    if !decoded_path.starts_with("/api/v1/wg-auth/callback/") {
        return Err("Refused WG authorize_url with unexpected redirect_uri path".to_string());
    }
    Ok(())
}

pub fn validate_wg_login_url(raw: &str, realm: &str, expected_server_url: &str) -> Result<(), String> {
    let (expected_openid_host, realm_wg_hosts): (&str, &[&str]) = match realm {
        "na" => (
            "na.wargaming.net",
            &[
                "na.wargaming.net",
                "wargaming.net",
                "api.worldoftanks.com",
                "worldoftanks.com",
                "worldofwarships.com",
            ],
        ),
        "eu" => (
            "eu.wargaming.net",
            &[
                "eu.wargaming.net",
                "wargaming.net",
                "api.worldoftanks.eu",
                "worldoftanks.eu",
                "worldofwarships.eu",
            ],
        ),
        "asia" => (
            "asia.wargaming.net",
            &[
                "asia.wargaming.net",
                "wargaming.net",
                "api.worldoftanks.asia",
                "worldoftanks.asia",
                "worldofwarships.asia",
            ],
        ),
        _ => return Err("Unsupported WG realm".to_string()),
    };
    if raw.bytes().any(|b| b <= 0x20 || b == 0x7F) || raw.contains('\\') {
        return Err("Refused malformed WG authorize_url".to_string());
    }
    let parsed = Url::parse(raw).map_err(|_| "Invalid WG authorize_url".to_string())?;
    if parsed.scheme() != "https"
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.port().is_some()
        || parsed.fragment().is_some()
    {
        return Err("Refused invalid WG authorize_url".to_string());
    }
    let host = parsed
        .host_str()
        .ok_or_else(|| "Refused invalid WG authorize_url".to_string())?;
    if host != expected_openid_host && host != "wargaming.net" {
        return Err("Refused invalid WG authorize_url".to_string());
    }
    if has_unsafe_path_segments(parsed.path()) {
        return Err("Refused unsafe WG OpenID path".to_string());
    }
    let decoded_path = percent_decode_utf8(parsed.path())?;
    let allowed_path = decoded_path.starts_with("/id/openid/")
        || decoded_path.starts_with("/id/login/")
        || decoded_path.starts_with("/id/signin/");
    if !allowed_path {
        return Err("Refused invalid WG OpenID path".to_string());
    }

    // Reject duplicate sensitive query keys (HTTP Parameter Pollution) and validate redirect targets.
    let mut seen_keys = std::collections::HashSet::new();
    for (k, v) in parsed.query_pairs() {
        let key = k.as_ref();
        if matches!(
            key,
            "openid.return_to" | "openid.realm" | "openid.trust_root" | "redirect_uri" | "next"
        ) && !seen_keys.insert(key.to_string())
        {
            return Err("Refused duplicate redirect parameter in WG authorize_url".to_string());
        }
        match key {
            "openid.return_to" | "openid.realm" | "openid.trust_root" => {
                let target = Url::parse(v.as_ref())
                    .map_err(|_| "Refused invalid OpenID return_to URL".to_string())?;
                if target.scheme() != "https"
                    || !target.username().is_empty()
                    || target.password().is_some()
                    || target.port().is_some()
                    || target.fragment().is_some()
                    || has_unsafe_path_segments(target.path())
                {
                    return Err("Refused invalid OpenID return_to URL".to_string());
                }
                let t_host = target.host_str().unwrap_or("");
                if realm_wg_hosts.contains(&t_host) {
                    // Check any nested redirect_uri inside WG's return_to query
                    let mut seen_nested = false;
                    for (nk, nv) in target.query_pairs() {
                        if nk == "redirect_uri" {
                            if seen_nested {
                                return Err("Refused duplicate nested redirect_uri".to_string());
                            }
                            seen_nested = true;
                            validate_callback_redirect_uri(nv.as_ref(), expected_server_url)?;
                        }
                    }
                } else {
                    validate_callback_redirect_uri(v.as_ref(), expected_server_url)?;
                }
            }
            "redirect_uri" => {
                validate_callback_redirect_uri(v.as_ref(), expected_server_url)?;
            }
            "next" => {
                let val = v.as_ref();
                if val.starts_with('/') {
                    if val.starts_with("//") || has_unsafe_path_segments(val) {
                        return Err("Refused unsafe next parameter".to_string());
                    }
                    let dec = percent_decode_utf8(val)?;
                    if !dec.starts_with("/id/") || dec.starts_with("/id/logout") {
                        return Err("Refused unexpected next path".to_string());
                    }
                } else {
                    let target = Url::parse(val)
                        .map_err(|_| "Refused invalid next URL".to_string())?;
                    let t_host = target.host_str().unwrap_or("");
                    if target.scheme() != "https"
                        || !target.username().is_empty()
                        || target.password().is_some()
                        || target.port().is_some()
                        || target.fragment().is_some()
                        || !realm_wg_hosts.contains(&t_host)
                        || has_unsafe_path_segments(target.path())
                    {
                        return Err("Refused untrusted next URL".to_string());
                    }
                }
            }
            _ => {}
        }
    }
    Ok(())
}

pub fn is_valid_server_url(raw: &str) -> bool {
    let Ok(parsed) = Url::parse(raw) else {
        return false;
    };
    if !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return false;
    }
    match parsed.scheme() {
        "https" => parsed.host_str().is_some(),
        "http" => matches!(parsed.host_str(), Some("127.0.0.1") | Some("localhost")),
        _ => false,
    }
}

/// Loops cleanly ignoring browser preconnects, `/favicon.ico`, and invalid probes until
/// a genuine `GET /callback` matching `expected_state` arrives.
async fn wait_for_loopback_callback(
    listener: TcpListener,
    expected_state: &str,
) -> Result<String, String> {
    loop {
        let (mut stream, _) = listener
            .accept()
            .await
            .map_err(|e| format!("Loopback accept failed: {e}"))?;
        let mut buf = [0u8; 4096];
        let Ok(n) = stream.read(&mut buf).await else {
            continue;
        };
        if n == 0 {
            continue;
        }
        let req_str = String::from_utf8_lossy(&buf[..n]);
        let first_line = req_str.lines().next().unwrap_or("");
        let mut parts = first_line.split_whitespace();
        let method = parts.next().unwrap_or("");
        let path_and_query = parts.next().unwrap_or("/");

        if method != "GET" || !path_and_query.starts_with("/callback") {
            let not_found = "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
            let _ = stream.write_all(not_found.as_bytes()).await;
            let _ = stream.shutdown().await;
            continue;
        }

        let Ok(fake_url) = Url::parse(&format!("http://127.0.0.1{path_and_query}")) else {
            continue;
        };
        let mut code = None;
        let mut state = None;
        let mut oauth_err = None;
        for (k, v) in fake_url.query_pairs() {
            match k.as_ref() {
                "exchange_code" => code = Some(v.into_owned()),
                "state" => state = Some(v.into_owned()),
                "error" => oauth_err = Some(v.into_owned()),
                _ => {}
            }
        }

        if state.as_deref() != Some(expected_state) {
            let bad = "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
            let _ = stream.write_all(bad.as_bytes()).await;
            let _ = stream.shutdown().await;
            continue;
        }

        if let Some(err_val) = oauth_err {
            let html = "<!doctype html><html><body style='font-family:sans-serif;text-align:center;padding:60px;background:#f8fafd;color:#0f172a'><h2>❌ 授权已取消 / Authorization Cancelled</h2><p>您可以关闭此标签页并返回桌面客户端。</p></body></html>";
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                html.len(),
                html
            );
            let _ = stream.write_all(resp.as_bytes()).await;
            let _ = stream.shutdown().await;
            return Err(format!("Authorization cancelled: {err_val}"));
        }

        if let Some(c) = code {
            let html = "<!doctype html><html><body style='font-family:sans-serif;text-align:center;padding:60px;background:#f8fafd;color:#0f172a'><h2>✅ 授权已完成 / Authorization Received</h2><p>您可以关闭此标签页并返回「水表警察」桌面客户端完成登录。</p></body></html>";
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                html.len(),
                html
            );
            let _ = stream.write_all(resp.as_bytes()).await;
            let _ = stream.shutdown().await;
            return Ok(c);
        }

        let bad_html = "<!doctype html><html><body style='font-family:sans-serif;text-align:center;padding:60px;background:#f8fafd;color:#0f172a'><h2>❌ 授权失败 / Authorization Failed</h2><p>回调缺少授权码 / Missing authorization code in callback.</p></body></html>";
        let bad_resp = format!(
            "HTTP/1.1 400 Bad Request\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            bad_html.len(),
            bad_html
        );
        let _ = stream.write_all(bad_resp.as_bytes()).await;
        let _ = stream.shutdown().await;
        return Err("Missing authorization code in callback".to_string());
    }
}

fn read_keyring(user: &str) -> Option<String> {
    keyring::Entry::new(KEYRING_SERVICE, user)
        .ok()
        .and_then(|e| e.get_password().ok())
}

fn write_keyring(user: &str, value: &str) -> Result<(), String> {
    keyring::Entry::new(KEYRING_SERVICE, user)
        .map_err(|e| e.to_string())?
        .set_password(value)
        .map_err(|e| e.to_string())
}

fn delete_keyring(user: &str) -> Result<(), String> {
    keyring::Entry::new(KEYRING_SERVICE, user)
        .map_err(|e| e.to_string())?
        .delete_credential()
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_server_urls_strictly() {
        assert!(is_valid_server_url("https://stats.example.com"));
        assert!(is_valid_server_url("http://127.0.0.1:8080"));
        assert!(is_valid_server_url("http://localhost:8080"));
        assert!(!is_valid_server_url("http://evil.example.com"));
        assert!(!is_valid_server_url("https://stats.example.com?foo=bar"));
        assert!(!is_valid_server_url("https://user:pass@stats.example.com"));
        assert!(!is_valid_server_url("javascript:alert(1)"));
    }

    #[test]
    fn validates_discord_authorize_url_strictly() {
        assert!(validate_discord_authorize_url(
            "https://discord.com/oauth2/authorize?client_id=123&response_type=code&scope=identify"
        )
        .is_ok());
        assert!(validate_discord_authorize_url("https://evil.com/oauth2/authorize").is_err());
        assert!(validate_discord_authorize_url("https://discord.com/other").is_err());
        assert!(validate_discord_authorize_url("http://discord.com/oauth2/authorize").is_err());
    }

    #[test]
    fn validates_wg_login_url_strictly() {
        let srv = "https://stats.example.com";
        // Real captured Wargaming nofollow=1 OpenID URLs across NA, EU, and ASIA
        let dev_srv = "https://wows-dev.edwardcheng.net";
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6af74a55%7D%7BA0uzJw%3D%3D%7D&openid.ax.if_available=ext0%2Cext1%2Cext2%2Cext3&openid.ax.mode=fetch_request&openid.ax.type.ext0=http%3A%2F%2Faxschema.openid.wargaming.net%2Fidentity%2Fsso%2Fnotifications%2Fdisable&openid.ax.type.ext1=http%3A%2F%2Faxschema.openid.wargaming.net%2Fspa%2Fid&openid.ax.type.ext2=http%3A%2F%2Faxschema.org%2FnamePerson%2Ffriendly&openid.ax.type.ext3=http%3A%2F%2Faxschema.openid.wargaming.net%2Fidentity%2Flanguage&openid.claimed_id=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.identity=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0%2Fidentifier_select&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0&openid.ns.ax=http%3A%2F%2Fopenid.net%2Fsrv%2Fax%2F1.0&openid.realm=https%3A%2F%2Fapi.worldoftanks.com%2F&openid.return_to=https%3A%2F%2Fapi.worldoftanks.com%2Fid%2Fcomplete%2F%3Fredirect_uri%3Dhttps%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123%26application_id%3DREDACTED_APP_ID%26language%3Den%26expires_at%3D1796135137%26janrain_nonce%3D2026-12-01T13%253A25%253A38ZHMyzZD",
            "na",
            dev_srv
        )
        .is_ok());
        assert!(validate_wg_login_url(
            "https://eu.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6aef20de%7D%7BEq07Hw%3D%3D%7D&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0&openid.realm=https%3A%2F%2Fapi.worldoftanks.eu%2F&openid.return_to=https%3A%2F%2Fapi.worldoftanks.eu%2Fid%2Fcomplete%2F%3Fredirect_uri%3Dhttps%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123%26application_id%3DREDACTED_APP_ID%26language%3Den%26expires_at%3D1796135137%26janrain_nonce%3D2026-12-01T13%253A25%253A39ZIW0xko",
            "eu",
            dev_srv
        )
        .is_ok());
        assert!(validate_wg_login_url(
            "https://asia.wargaming.net/id/openid/?openid.assoc_handle=%7BHMAC-SHA1%7D%7B6af7476d%7D%7B%2FQwjGQ%3D%3D%7D&openid.mode=checkid_setup&openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0&openid.realm=https%3A%2F%2Fapi.worldoftanks.asia%2F&openid.return_to=https%3A%2F%2Fapi.worldoftanks.asia%2Fid%2Fcomplete%2F%3Fredirect_uri%3Dhttps%253A%252F%252Fwows-dev.edwardcheng.net%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fteststate123%26application_id%3DREDACTED_APP_ID%26language%3Dth%26expires_at%3D1796135137%26janrain_nonce%3D2026-12-01T13%253A25%253A40Z5ylrlm",
            "asia",
            dev_srv
        )
        .is_ok());
        // Server-resolved nofollow=1 OpenID URLs (regional + apex)
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/openid/?openid.ns=http%3A%2F%2Fspecs.openid.net%2Fauth%2F2.0&openid.return_to=https%3A%2F%2Fapi.worldoftanks.com%2Fwot%2Fauth%2Flogin%2Fopenid%2F%3Fredirect_uri%3Dhttps%253A%252F%252Fstats.example.com%252Fapi%252Fv1%252Fwg-auth%252Fcallback%252Fst123",
            "na",
            srv
        )
        .is_ok());
        assert!(validate_wg_login_url(
            "https://eu.wargaming.net/id/openid/?openid.mode=checkid_setup",
            "eu",
            srv
        )
        .is_ok());
        assert!(validate_wg_login_url(
            "https://asia.wargaming.net/id/openid/?openid.mode=checkid_setup",
            "asia",
            srv
        )
        .is_ok());
        assert!(validate_wg_login_url(
            "https://wargaming.net/id/openid/?openid.mode=checkid_setup",
            "na",
            srv
        )
        .is_ok());
        // Cross-realm, .ru, non-login paths, dot-segments, %2e%2e, userinfo, ports, http, fragments rejected
        assert!(validate_wg_login_url("https://eu.wargaming.net/id/openid/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://ru.wargaming.net/id/openid/", "eu", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net/shop/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net/id/logout/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net/id/../shop/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net/id/%2e%2e/shop/", "na", srv).is_err());
        assert!(validate_wg_login_url("http://na.wargaming.net/id/openid/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net:8443/id/openid/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://user:pass@na.wargaming.net/id/openid/", "na", srv).is_err());
        assert!(validate_wg_login_url("https://na.wargaming.net/id/openid/#frag", "na", srv).is_err());
        // OpenID open-redirect / phishing targets and HPP rejected
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/openid/?openid.return_to=https%3A%2F%2Fevil.example.com%2Fsteal",
            "na",
            srv
        )
        .is_err());
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/openid/?openid.return_to=https%3A%2F%2Fapi.worldoftanks.com%2Fwot%2Fauth%2Flogin%2F%3Fredirect_uri%3Dhttps%253A%252F%252Fevil.example.com%252Fcb",
            "na",
            srv
        )
        .is_err());
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/signin/?next=https%3A%2F%2Fevil.example.com",
            "na",
            srv
        )
        .is_err());
        assert!(validate_wg_login_url(
            "https://na.wargaming.net/id/openid/?openid.return_to=https%3A%2F%2Fapi.worldoftanks.com%2Fwot%2Fauth%2F&openid.return_to=https%3A%2F%2Fevil.example.com%2F",
            "na",
            srv
        )
        .is_err());
        // Legacy direct /wot/auth/login/ URLs (which expose application_id) rejected
        assert!(validate_wg_login_url(
            "https://api.worldoftanks.com/wot/auth/login/?application_id=abc&redirect_uri=https%3A%2F%2Fstats.example.com%2Fapi%2Fv1%2Fwg-auth%2Fcallback%2Fst123",
            "na",
            srv
        )
        .is_err());
    }

    #[test]
    fn generates_valid_s256_pkce_pair() {
        let (v, c) = generate_pkce();
        assert!(v.len() >= 40);
        let recomputed = URL_SAFE_NO_PAD.encode(Sha256::digest(v.as_bytes()));
        assert_eq!(c, recomputed);
    }
}
