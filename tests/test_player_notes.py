from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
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

        saved = client.put(f"{url}/tags", headers=mine, json={"nickname": "Foe", "add": [" 大佬 ", "大佬", "脏车"]})
        assert saved.json()["note"]["tags"] == ["大佬", "脏车"]
        entry = client.post(f"{url}/entries", headers=mine, json={"text": "  抢点很快 ", "map_name": "冲绳"}).json()["note"]
        assert entry["nickname"] == "Foe"
        assert (entry["entries"][0]["text"], entry["entries"][0]["map_name"]) == ("抢点很快", "冲绳")

        assert client.get("/api/v1/notes", headers=theirs).json() == {"notes": []}
        assert client.delete(url, headers=theirs).status_code == 200
        assert len(client.get("/api/v1/notes", headers=mine).json()["notes"]) == 1

        client.put(f"{url}/tags", headers=mine, json={"remove": ["大佬", "脏车"]})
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
        assert client.put("/api/v1/notes/mars/7/tags", headers=h, json={"add": ["a"]}).status_code == 422
        assert client.put("/api/v1/notes/na/0/tags", headers=h, json={"add": ["a"]}).status_code == 422
        for tags in (["x" * 17], ["  "], [str(i) for i in range(9)]):
            assert client.put(f"{url}/tags", headers=h, json={"add": tags}).status_code == 422
        assert client.post(f"{url}/entries", headers=h, json={"text": "  "}).status_code == 422
        for i in range(50):
            assert client.post(f"{url}/entries", headers=h, json={"text": str(i)}).status_code == 200
        full = client.post(f"{url}/entries", headers=h, json={"text": "one more"})
        assert (full.status_code, full.json()["detail"]) == (409, "entry_limit_reached")
        with pytest.raises(ValueError, match="note_limit_reached"):
            container.accounts.update_player_note(user.id, "na", 8, change=lambda n: n["tags"].append("a"), max_players=1)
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
        # Late writes for accounts that are gone leave nothing behind.
        for gone in (me.id, shell.id):
            with pytest.raises(ValueError, match="account_not_found"):
                tag(gone, 3, "late")
            assert acc.list_player_notes(gone) == []
    finally:
        dbm.close()


def test_tag_changes_from_two_clients_both_survive(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        _, h = _user(container, "me")
        url = "/api/v1/notes/na/7/tags"
        client.put(url, headers=h, json={"add": ["a", "b"]})
        client.put(url, headers=h, json={"add": ["c"]})  # neither knows about the other's change
        out = client.put(url, headers=h, json={"add": ["d"], "remove": ["a"]}).json()["note"]
        assert out["tags"] == ["b", "c", "d"]
        full = client.put(url, headers=h, json={"add": ["e", "f", "g", "h", "i", "j"]})
        assert (full.status_code, full.json()["detail"]) == (409, "tag_limit_reached")
    finally:
        dbm.close()


def test_notes_above_the_limit_after_linking_can_be_trimmed(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        me, h = _user(container, "me")
        shell = acc.upsert_discord_account(discord_user_id="900", discord_username="d", display_name="D", avatar_url="",
                                           is_approved=True, is_admin=False)
        for owner, prefix in ((me.id, "m"), (shell.id, "s")):
            acc.update_player_note(owner, "na", 1, change=lambda n, x=prefix: n["tags"].extend(f"{x}{i}" for i in range(8)))
        acc.link_discord_account(app_account_id=me.id, discord_user_id="900", discord_username="d", avatar_url="")
        url = "/api/v1/notes/na/1/tags"
        assert len(client.get("/api/v1/notes", headers=h).json()["notes"][0]["tags"]) == 16
        assert client.put(url, headers=h, json={"add": ["new"]}).status_code == 409
        assert len(client.put(url, headers=h, json={"remove": ["m0"]}).json()["note"]["tags"]) == 15
    finally:
        dbm.close()


def test_notes_survive_an_older_build_removing_the_account(tmp_path: Path) -> None:
    _, container, dbm = _build_test_app(tmp_path)
    try:
        me, _ = _user(container, "me")
        container.accounts.update_player_note(me.id, "na", 1, change=lambda n: n["tags"].append("a"))
        assert dbm.db.query("PRAGMA foreign_key_list(player_notes)") == []  # nothing to cascade from
        with dbm.db.transaction() as tx:
            tx.execute("DELETE FROM app_accounts WHERE id = ?", [me.id])
        assert len(container.accounts.list_player_notes(me.id)) == 1
    finally:
        dbm.close()
