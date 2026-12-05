from __future__ import annotations

from pathlib import Path

from test_accounts_and_api import _build_test_app
from test_admin_console import NOW, _match

DAY = 86_400


def test_match_list_range_cursor_and_counts(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        me = acc.create_email_account(email="me@example.com", password_hash="h", display_name="Me",
                                      is_approved=True, email_verified=True)
        other = acc.create_email_account(email="o@example.com", password_hash="h", display_name="O",
                                         is_approved=True, email_verified=True)
        # Three matches tied at the same start time straddle a page boundary.
        for mid in ("t1", "t2", "t3"):
            acc.save_live_match(_match(me.id, mid, started=NOW - 2 * DAY))
        acc.save_live_match(_match(me.id, "today", started=NOW - 100))
        acc.save_live_match(_match(me.id, "edge", started=NOW - 7 * DAY))  # exactly on a bound
        acc.save_live_match(_match(me.id, "old", started=NOW - 400 * DAY))
        acc.save_live_match(_match(other.id, "theirs", started=NOW - 2 * DAY))
        h = {"Authorization": f"Bearer {container.auth.issue_access_token(me)}"}

        legacy = client.get("/api/v1/radar/matches?limit=25", headers=h).json()["matches"]
        assert len(legacy) == 6 and legacy[0]["id"] == "today"

        since, until = NOW - 7 * DAY, NOW - DAY
        page1 = client.get(f"/api/v1/radar/matches?since={since}&until={until}&limit=2", headers=h).json()["matches"]
        assert [m["id"] for m in page1] == ["t3", "t2"]
        last = page1[-1]
        page2 = client.get(
            f"/api/v1/radar/matches?since={since}&until={until}&limit=2"
            f"&before_started={last['started_at']}&before_id={last['id']}",
            headers=h,
        ).json()["matches"]
        assert [m["id"] for m in page2] == ["t1", "edge"]
        assert client.get("/api/v1/radar/matches?before_started=1", headers=h).status_code == 422

        # Unfiltered first page + cursor continuation walks every row exactly once despite ties.
        walked: list[str] = []
        url = "/api/v1/radar/matches?limit=2"
        while True:
            page = client.get(url, headers=h).json()["matches"]
            walked += [m["id"] for m in page]
            if len(page) < 2:
                break
            url = f"/api/v1/radar/matches?limit=2&before_started={page[-1]['started_at']}&before_id={page[-1]['id']}"
        assert walked == ["today", "t3", "t2", "t1", "edge", "old"]

        bounds = [NOW - 365 * DAY, NOW - 30 * DAY, NOW - 7 * DAY, NOW - DAY]
        r = client.get(f"/api/v1/radar/matches/counts?bounds={','.join(map(str, bounds))}", headers=h)
        assert r.status_code == 200
        assert r.json()["counts"] == [1, 0, 0, 4, 1]  # owner-isolated; "edge" lands in [b2, b3)
        bad = client.get(f"/api/v1/radar/matches/counts?bounds={bounds[1]},{bounds[0]}", headers=h)
        assert bad.status_code == 422
        assert client.get("/api/v1/radar/matches/counts?bounds=abc", headers=h).status_code == 422
    finally:
        dbm.close()
