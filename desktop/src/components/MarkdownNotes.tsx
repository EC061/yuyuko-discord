import React from "react";

interface Props {
  content: string;
  emptyLabel?: string;
  className?: string;
}

/**
 * Lightweight, zero-dependency, XSS-safe Markdown renderer for release notes.
 * Supports headings (##/###), blockquotes (>), bullet lists (-/*), paragraphs,
 * **bold**, and inline `code` without using dangerouslySetInnerHTML.
 */
function renderInline(text: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const tok = match[0];
    if (tok.startsWith("**") && tok.endsWith("**")) {
      nodes.push(
        <strong key={key++} className="font-semibold text-[var(--text-primary)]">
          {tok.slice(2, -2)}
        </strong>
      );
    } else if (tok.startsWith("`") && tok.endsWith("`")) {
      nodes.push(
        <code
          key={key++}
          className="px-1 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-color)] font-mono text-[11px] text-[var(--text-primary)]"
        >
          {tok.slice(1, -1)}
        </code>
      );
    }
    lastIndex = match.index + tok.length;
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

export const MarkdownNotes: React.FC<Props> = ({ content, emptyLabel = "(No release notes provided)", className = "" }) => {
  const trimmed = (content || "").trim();
  if (!trimmed) {
    return <p className="text-[12px] text-[var(--text-muted)]">{emptyLabel}</p>;
  }

  const lines = trimmed.replace(/\r\n/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const line = raw.trim();

    if (!line) {
      i += 1;
      continue;
    }

    // Headings (#, ##, ###)
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(line);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const headingText = headingMatch[2];
      const cls =
        level === 1
          ? "text-[14px] font-bold text-[var(--text-primary)] tracking-tight"
          : level === 2
            ? "text-[13px] font-bold text-[var(--text-primary)] tracking-tight"
            : "text-[11.5px] font-bold uppercase tracking-wide text-[var(--text-muted)] pt-1";
      blocks.push(
        <div key={key++} className={cls}>
          {renderInline(headingText)}
        </div>
      );
      i += 1;
      continue;
    }

    // Blockquotes (consecutive lines starting with >)
    if (line.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={key++}
          className="pl-2.5 py-1 border-l-2 border-[var(--accent)] bg-[var(--bg-subtle)]/60 rounded-r-md text-[11.5px] leading-relaxed text-[var(--text-secondary)] space-y-0.5"
        >
          {quoteLines.map((ql, idx) => (
            <p key={idx}>{renderInline(ql)}</p>
          ))}
        </blockquote>
      );
      continue;
    }

    // Bullet lists (consecutive lines starting with - or *)
    if (/^[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={key++} className="list-disc pl-4 space-y-1 text-[12px] leading-relaxed text-[var(--text-secondary)]">
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ul>
      );
      continue;
    }

    // Regular paragraph (merge consecutive plain lines)
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^#{1,3}\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith(">") &&
      !/^[-*]\s+/.test(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <p key={key++} className="text-[12px] leading-relaxed text-[var(--text-secondary)]">
        {renderInline(paraLines.join(" "))}
      </p>
    );
  }

  return <div className={`space-y-2 ${className}`}>{blocks}</div>;
};
