from __future__ import annotations

from pathlib import Path
from typing import Any

from test_accounts_and_api import _build_test_app


def _user(container: Any, name: str) -> tuple[Any, dict[str, str]]:
    user = container.accounts.create_email_account(
        email=f"{name}@example.com", password_hash="h", display_name=name, is_approved=True, email_verified=True
    )
    return user, {"Authorization": f"Bearer {container.auth.issue_access_token(user)}"}


def test_notes_are_private_and_empty_notes_disappear(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        _, mine = _user(container, "me")
        _, theirs = _user(container, "other")
        url = "/api/v1/notes/asia/2001"
        assert client.get("/api/v1/notes").status_code == 401

        saved = client.put(f"{url}/tags", headers=mine, json={"nickname": "Foe", "tags": [" 大佬 ", "大佬", "脏车"]})
        assert saved.json()["note"]["tags"] == ["大佬", "脏车"]
        entry = client.post(f"{url}/entries", headers=mine, json={"text": "  抢点很快 ", "map_name": "冲绳"}).json()["note"]
        assert entry["nickname"] == "Foe"
        assert (entry["entries"][0]["text"], entry["entries"][0]["map_name"]) == ("抢点很快", "冲绳")

        assert client.get("/api/v1/notes", headers=theirs).json() == {"notes": []}
        assert client.delete(url, headers=theirs).status_code == 200
        assert len(client.get("/api/v1/notes", headers=mine).json()["notes"]) == 1

        client.put(f"{url}/tags", headers=mine, json={"tags": []})
        entry_id = entry["entries"][0]["id"]
        assert client.delete(f"{url}/entries/{entry_id}", headers=mine).json() == {"note": None}
        assert client.get("/api/v1/notes", headers=mine).json() == {"notes": []}
    finally:
        dbm.close()


def test_note_validation_and_limits(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        user, h = _user(container, "me")
        url = "/api/v1/notes/na/7"
        assert client.put("/api/v1/notes/mars/7/tags", headers=h, json={"tags": ["a"]}).status_code == 422
        assert client.put("/api/v1/notes/na/0/tags", headers=h, json={"tags": ["a"]}).status_code == 422
        for tags in (["x" * 17], ["  "], [str(i) for i in range(9)]):
            assert client.put(f"{url}/tags", headers=h, json={"tags": tags}).status_code == 422
        assert client.post(f"{url}/entries", headers=h, json={"text": "  "}).status_code == 422
        for i in range(50):
            assert client.post(f"{url}/entries", headers=h, json={"text": str(i)}).status_code == 200
        full = client.post(f"{url}/entries", headers=h, json={"text": "one more"})
        assert (full.status_code, full.json()["detail"]) == (409, "entry_limit_reached")
        try:
            container.accounts.update_player_note(user.id, "na", 8, change=lambda n: n["tags"].append("a"), max_players=1)
            raise AssertionError("limit not enforced")
        except ValueError as exc:
            assert str(exc) == "note_limit_reached"
    finally:
        dbm.close()


def test_notes_follow_account_merge_and_deletion(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        me, _ = _user(container, "me")
        shell = acc.upsert_discord_account(discord_user_id="900", discord_username="d", display_name="D", avatar_url="",
                                           is_approved=True, is_admin=False)

        def tag(owner: str, player: int, name: str) -> None:
            acc.update_player_note(owner, "na", player, change=lambda n: n["tags"].append(name))

        tag(me.id, 1, "mine")
        tag(shell.id, 1, "theirs")
        tag(shell.id, 2, "only")
        acc.link_discord_account(app_account_id=me.id, discord_user_id="900", discord_username="d", avatar_url="")
        assert {n["account_id"]: n["tags"] for n in acc.list_player_notes(me.id)} == {1: ["mine", "theirs"], 2: ["only"]}
        assert acc.list_player_notes(shell.id) == []
        acc.delete_account_admin(me.id, admin_actor="t")
        assert acc.list_player_notes(me.id) == []
    finally:
        dbm.close()
