"""Private notebook on players met in battle: tags and dated remarks, visible only to their owner."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints

from wows_bot.api.app import ApiContainer, get_approved_account, get_container
from wows_bot.config import Realm, normalize_realm
from wows_bot.db.accounts_repo import AppAccount

router = APIRouter(prefix="/notes", tags=["notes"])

# Linking two accounts can leave a note above these limits. Nothing is dropped then: removing always
# works, and adding works again once the note is below the limit.
MAX_TAGS_PER_PLAYER = 8
MAX_ENTRIES_PER_PLAYER = 50

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PlayerId = Annotated[int, Path(gt=0, le=2**53)]


class TagsRequest(BaseModel):
    """Changes rather than the whole list, so two clients never overwrite each other's tags."""

    nickname: str = Field(default="", max_length=64)
    add: list[Tag] = Field(default_factory=list, max_length=MAX_TAGS_PER_PLAYER)
    remove: list[str] = Field(default_factory=list, max_length=64)


class EntryRequest(BaseModel):
    nickname: str = Field(default="", max_length=64)
    text: Text
    map_name: str = Field(default="", max_length=128)
    ship_name_zh: str = Field(default="", max_length=64)
    ship_name_en: str = Field(default="", max_length=64)


def _realm(value: str) -> Realm:
    realm = normalize_realm(value)
    if realm is None:
        raise HTTPException(status_code=422, detail="invalid_realm")
    return realm


async def _change(
    container: ApiContainer, account: AppAccount, realm: str, account_id: int, change: Callable[[dict[str, Any]], None]
) -> dict[str, Any]:
    try:
        note = await asyncio.to_thread(
            container.accounts.update_player_note, account.id, _realm(realm), account_id, change=change
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"note": note}


@router.get("")
async def list_notes(
    account: AppAccount = Depends(get_approved_account), container: ApiContainer = Depends(get_container)
) -> dict[str, Any]:
    return {"notes": await asyncio.to_thread(container.accounts.list_player_notes, account.id)}


@router.put("/{realm}/{account_id}/tags")
async def change_tags(
    realm: str,
    account_id: PlayerId,
    body: TagsRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    def change(note: dict[str, Any]) -> None:
        kept = [t for t in note["tags"] if t not in body.remove]
        tags = list(dict.fromkeys([*kept, *body.add]))
        if len(tags) > MAX_TAGS_PER_PLAYER and len(tags) > len(kept):
            raise ValueError("tag_limit_reached")
        note["tags"] = tags
        note["nickname"] = body.nickname or note["nickname"]

    return await _change(container, account, realm, account_id, change)


@router.post("/{realm}/{account_id}/entries")
async def add_entry(
    realm: str,
    account_id: PlayerId,
    body: EntryRequest,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    def change(note: dict[str, Any]) -> None:
        if len(note["entries"]) >= MAX_ENTRIES_PER_PLAYER:
            raise ValueError("entry_limit_reached")
        entry = {"id": uuid.uuid4().hex, "at": int(time.time()), **body.model_dump(exclude={"nickname"})}
        note["entries"].insert(0, entry)
        note["nickname"] = body.nickname or note["nickname"]

    return await _change(container, account, realm, account_id, change)


@router.delete("/{realm}/{account_id}/entries/{entry_id}")
async def delete_entry(
    realm: str,
    account_id: PlayerId,
    entry_id: str,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, Any]:
    def change(note: dict[str, Any]) -> None:
        note["entries"] = [e for e in note["entries"] if e["id"] != entry_id]

    return await _change(container, account, realm, account_id, change)


@router.delete("/{realm}/{account_id}")
async def delete_note(
    realm: str,
    account_id: PlayerId,
    account: AppAccount = Depends(get_approved_account),
    container: ApiContainer = Depends(get_container),
) -> dict[str, bool]:
    await asyncio.to_thread(container.accounts.delete_player_note, account.id, _realm(realm), account_id)
    return {"ok": True}
