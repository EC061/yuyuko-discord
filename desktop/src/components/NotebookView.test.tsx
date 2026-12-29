// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../lib/bridge";
import { PlayerNotesProvider, type PlayerNote } from "../lib/playerNotes";
import { NotebookView } from "./NotebookView";
import { PlayerNoteEditor } from "./PlayerNoteEditor";

vi.mock("../lib/bridge", () => ({ apiRequest: vi.fn() }));
const api = vi.mocked(apiRequest);
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, body }) as never;
const note = (over: Partial<PlayerNote> = {}): PlayerNote => ({
  realm: "asia", account_id: 7, nickname: "Foe", tags: ["大佬"], entries: [], created_at: 1, updated_at: 1, ...over,
});
const target = { realm: "asia" as const, account_id: 7, nickname: "Foe" };

beforeEach(() => api.mockReset());
afterEach(cleanup);

describe("notebook", () => {
  it("adds and removes tags, and saves the battle with a remark", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    render(
      <PlayerNotesProvider>
        <PlayerNoteEditor target={target} lang="zh" battle={{ map_name: "冲绳", ship_name_zh: "大和", ship_name_en: "Yamato" }} />
      </PlayerNotesProvider>
    );
    await screen.findByLabelText("取下标签 大佬");
    api.mockResolvedValueOnce(reply({ note: note({ tags: ["大佬", "坑"] }) }));
    fireEvent.click(screen.getByLabelText("贴上标签 坑"));
    await screen.findByLabelText("取下标签 坑");
    expect(api).toHaveBeenLastCalledWith("PUT", "/api/v1/notes/asia/7/tags", { nickname: "Foe", add: ["坑"] });

    api.mockResolvedValueOnce(reply({ note: note({ entries: [
      { id: "e1", at: 1798303947, text: "抢点快", map_name: "冲绳", ship_name_zh: "大和", ship_name_en: "Yamato" },
    ] }) }));
    fireEvent.change(screen.getByLabelText("记一笔"), { target: { value: " 抢点快 " } });
    fireEvent.click(screen.getByText("记下"));
    expect(await screen.findByText("抢点快")).toBeTruthy();
    expect(screen.getByText(/冲绳 · 大和/)).toBeTruthy();
    expect(api.mock.calls.at(-1)?.[2]).toMatchObject({ text: "抢点快", map_name: "冲绳" });
  });

  it("keeps the draft and says so when saving fails", async () => {
    api.mockResolvedValueOnce(reply({ notes: [] }));
    render(<PlayerNotesProvider><PlayerNoteEditor target={target} lang="en" /></PlayerNotesProvider>);
    api.mockResolvedValueOnce(reply({ detail: "x" }, 500));
    fireEvent.change(await screen.findByLabelText("Remark"), { target: { value: "hello" } });
    fireEvent.click(screen.getByText("Save"));
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't save");
    expect((screen.getByLabelText("Remark") as HTMLInputElement).value).toBe("hello");
  });

  it("does not allow changes until the notes are loaded", async () => {
    api.mockResolvedValueOnce(reply({}, 500));
    render(<PlayerNotesProvider><PlayerNoteEditor target={target} lang="zh" /></PlayerNotesProvider>);
    expect(screen.getByRole("status")).toBeTruthy();
    await screen.findByRole("alert");
    expect(screen.queryByLabelText("贴上标签 坑")).toBeNull();
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    fireEvent.click(screen.getByText("重试"));
    expect(await screen.findByLabelText("取下标签 大佬")).toBeTruthy();
  });

  it("sends changes to one player one after another", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note({ tags: ["a", "b"] })] }));
    const editor = (key: string) => <PlayerNoteEditor key={key} target={target} lang="en" />;
    const { rerender } = render(<PlayerNotesProvider>{editor("1")}</PlayerNotesProvider>);
    await screen.findByLabelText("Remove tag a");
    let finishFirst: (v: never) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((r) => { finishFirst = r as typeof finishFirst; }));
    fireEvent.click(screen.getByLabelText("Remove tag a"));
    rerender(<PlayerNotesProvider>{editor("2")}</PlayerNotesProvider>); // drawer closed and reopened
    api.mockResolvedValueOnce(reply({ note: note({ tags: ["c"] }) }));
    fireEvent.click(screen.getByLabelText("Remove tag b"));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2)); // the second waits for the first
    finishFirst(reply({ note: note({ tags: ["b"] }) }));
    expect(await screen.findByLabelText("Remove tag c")).toBeTruthy();
    expect(api).toHaveBeenCalledTimes(3);
  });

  it("lists, searches and deletes after confirmation", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note(), note({ account_id: 8, nickname: "Mate", tags: ["好队友"] })] }));
    render(<PlayerNotesProvider><NotebookView lang="zh" /></PlayerNotesProvider>);
    await screen.findByText("Mate");
    fireEvent.change(screen.getByLabelText("搜索"), { target: { value: "大佬" } });
    expect(screen.queryByText("Mate")).toBeNull();
    fireEvent.click(screen.getByLabelText("删除 Foe"));
    expect(api).toHaveBeenCalledTimes(1);
    api.mockResolvedValueOnce(reply({ ok: true }));
    fireEvent.click(screen.getByText("确认删除"));
    await waitFor(() => expect(screen.queryByText("Foe")).toBeNull());
    expect(api).toHaveBeenLastCalledWith("DELETE", "/api/v1/notes/asia/7", undefined);
  });

  it("offers a retry when loading fails", async () => {
    api.mockResolvedValueOnce(reply({}, 500));
    render(<PlayerNotesProvider><NotebookView lang="en" /></PlayerNotesProvider>);
    await screen.findByRole("alert");
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    fireEvent.click(screen.getByText("Try again"));
    expect(await screen.findByText("Foe")).toBeTruthy();
  });
});
