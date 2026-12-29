// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../lib/bridge";
import { PlayerNotesProvider, canonicalTag, tagLabel, usePlayerNotes, type PlayerNote } from "../lib/playerNotes";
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

  /** Leaves the next request unanswered until the returned function is called. */
  const holdNext = () => {
    let finish: (v: never) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((r) => { finish = r as typeof finish; }));
    return (v: never) => finish(v);
  };

  it("sends changes to one player one after another, and none after signing out", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note({ tags: ["a", "b", "c"] })] }));
    let notes: ReturnType<typeof usePlayerNotes> = null;
    const Grab = () => { notes = usePlayerNotes(); return null; };
    const { unmount } = render(<PlayerNotesProvider><Grab /></PlayerNotesProvider>);
    await waitFor(() => expect(notes?.status).toBe("ready"));
    const finishFirst = holdNext();
    const results: boolean[] = [];
    void notes!.removeTag(target, "a").then((ok) => results.push(ok));
    void notes!.removeTag(target, "b").then((ok) => results.push(ok));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    const finishSecond = holdNext();
    finishFirst(reply({ note: note({ tags: ["b", "c"] }) }));
    await waitFor(() => expect(api).toHaveBeenCalledTimes(3)); // only now is the second one sent
    void notes!.addTag(target, "late").then((ok) => results.push(ok));
    unmount();
    finishSecond(reply({ note: note({ tags: ["c"] }) }));
    await waitFor(() => expect(results).toEqual([true, true, false]));
    expect(api).toHaveBeenCalledTimes(3); // "late" never reached the server
  });

  it("shows preset tags in the current language and stores them once", async () => {
    expect([canonicalTag(" unicum "), canonicalTag("大佬"), canonicalTag("Custom")]).toEqual(["大佬", "大佬", "Custom"]);
    expect([tagLabel("大佬", "en"), tagLabel("大佬", "zh"), tagLabel("Custom", "en")]).toEqual(["Unicum", "大佬", "Custom"]);
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    render(<PlayerNotesProvider><PlayerNoteEditor target={target} lang="en" /></PlayerNotesProvider>);
    expect(await screen.findByLabelText("Remove tag Unicum")).toBeTruthy();
    expect(screen.queryByLabelText("Add tag Unicum")).toBeNull();
    api.mockResolvedValueOnce(reply({ note: note({ tags: ["大佬", "坑"] }) }));
    fireEvent.click(screen.getByLabelText("Add tag Liability"));
    await screen.findByLabelText("Remove tag Liability");
    expect(api.mock.calls.at(-1)?.[2]).toMatchObject({ add: ["坑"] });
  });

  it("keeps unsaved text when the editor closes, and never offers saved text again", async () => {
    api.mockResolvedValueOnce(reply({ notes: [] }));
    const editor = (key: string) => <PlayerNotesProvider><PlayerNoteEditor key={key} target={target} lang="en" /></PlayerNotesProvider>;
    const { rerender } = render(editor("1"));
    fireEvent.change(await screen.findByLabelText("Remark"), { target: { value: "first" } });
    rerender(editor("2"));
    const input = () => screen.getByLabelText("Remark") as HTMLInputElement;
    const save = () => screen.getByText("Save") as HTMLButtonElement;
    expect(input().value).toBe("first");

    let finish = holdNext();
    fireEvent.click(save());
    rerender(editor("3")); // reopened before the answer
    expect(save().disabled).toBe(true);
    await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
    finish(reply({ note: note() }));
    await waitFor(() => expect(input().value).toBe(""));

    fireEvent.change(input(), { target: { value: "second" } });
    finish = holdNext();
    fireEvent.click(save());
    fireEvent.change(input(), { target: { value: "third" } }); // typed while saving
    await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
    finish(reply({ note: note() }));
    await waitFor(() => expect(save().disabled).toBe(false));
    expect(input().value).toBe("third");
  });

  it("keeps the open row when its last tag is removed", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    render(<PlayerNotesProvider><NotebookView lang="zh" /></PlayerNotesProvider>);
    fireEvent.click(await screen.findByText("Foe"));
    fireEvent.change(screen.getByLabelText("记一笔"), { target: { value: "还没写完" } });
    api.mockResolvedValueOnce(reply({ note: null }));
    fireEvent.click(screen.getByLabelText("取下标签 大佬"));
    await waitFor(() => expect(screen.queryByLabelText("取下标签 大佬")).toBeNull());
    expect((screen.getByLabelText("记一笔") as HTMLInputElement).value).toBe("还没写完");
  });

  it("does not move a row while it is open", async () => {
    const mate = note({ account_id: 8, nickname: "Mate", updated_at: 5 });
    api.mockResolvedValueOnce(reply({ notes: [mate, note()] }));
    render(<PlayerNotesProvider><NotebookView lang="zh" /></PlayerNotesProvider>);
    fireEvent.click(await screen.findByText("Foe"));
    const names = () => screen.getAllByText(/^(Foe|Mate)$/).map((e) => e.textContent);
    api.mockResolvedValueOnce(reply({ note: note({ tags: ["大佬", "坑"], updated_at: 9 }) }));
    fireEvent.click(screen.getByLabelText("贴上标签 坑"));
    await screen.findByLabelText("取下标签 坑");
    expect(names()).toEqual(["Mate", "Foe"]);
    api.mockResolvedValueOnce(reply({ note: null }));
    fireEvent.click(screen.getByLabelText("取下标签 坑"));
    await waitFor(() => expect(screen.queryByLabelText("取下标签 坑")).toBeNull());
    expect(names()).toEqual(["Mate", "Foe"]);
  });

  it("says so when deleting fails, and Escape cancels", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note()] }));
    render(<PlayerNotesProvider><NotebookView lang="zh" /></PlayerNotesProvider>);
    fireEvent.click(await screen.findByLabelText("删除 Foe"));
    fireEvent.keyDown(screen.getByText("确认删除"), { key: "Escape" });
    expect(screen.queryByText("确认删除")).toBeNull();
    fireEvent.click(screen.getByLabelText("删除 Foe"));
    api.mockResolvedValueOnce(reply({}, 500));
    fireEvent.click(screen.getByText("确认删除"));
    expect((await screen.findByRole("alert")).textContent).toContain("删除失败");
    expect(screen.getByText("Foe")).toBeTruthy();
  });

  it("lists, searches and deletes after confirmation", async () => {
    api.mockResolvedValueOnce(reply({ notes: [note(), note({ account_id: 8, nickname: "Mate", tags: ["好队友"] })] }));
    render(<PlayerNotesProvider><NotebookView lang="zh" /></PlayerNotesProvider>);
    await screen.findByText("Mate");
    for (const query of ["大佬", "unicum"]) {
      fireEvent.change(screen.getByLabelText("搜索"), { target: { value: query } });
      expect(screen.queryByText("Mate")).toBeNull();
      expect(screen.getByText("Foe")).toBeTruthy();
    }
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
