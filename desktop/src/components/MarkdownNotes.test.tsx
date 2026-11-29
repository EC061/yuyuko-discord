// @vitest-environment jsdom
import React from "react";
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MarkdownNotes } from "./MarkdownNotes";

describe("MarkdownNotes", () => {
  it("renders headings, blockquotes, lists, bold, and inline code without raw markdown markers", () => {
    const md = [
      "## 水表警察 Dev (`0.0.2-dev.21`)",
      "",
      "### What's Changed",
      "- Fix **post-game** timezone deadline (`radar.py`)",
      "- Auto switch between **Live Radar** and **Post-Game**",
      "",
      "> Dev channel (`dev` branch)",
    ].join("\n");

    const { container } = render(<MarkdownNotes content={md} />);
    expect(container.textContent).not.toContain("##");
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toContain("`");
    expect(container.querySelectorAll("ul > li").length).toBe(2);
    expect(container.querySelector("blockquote")).not.toBeNull();
    expect(container.querySelectorAll("code").length).toBeGreaterThanOrEqual(3);
    expect(container.querySelectorAll("strong").length).toBe(3);
    expect(screen.getByText("0.0.2-dev.21")).toBeTruthy();
  });

  it("treats embedded HTML tags as plain text (XSS-safe)", () => {
    const { container } = render(<MarkdownNotes content={"- <img src=x onerror=alert(1)>"} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});
