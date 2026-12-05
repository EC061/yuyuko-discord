import React from "react";

interface Props {
  content: string;
  emptyLabel?: string;
  className?: string;
  /** Smaller type for tight spots such as the floating update pop-up. */
  compact?: boolean;
}

/**
 * Lightweight, zero-dependency, XSS-safe Markdown renderer for release notes.
 * Supports headings (#/##/###), blockquotes (>), bullet lists (-/*) with indented continuation
 * lines, paragraphs, **bold**, inline `code` and [links](url), without dangerouslySetInnerHTML.
 * Links render as text (URL in the tooltip): the app webview must never navigate away.
 */
function renderInline(text: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/g;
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
          {renderInline(tok.slice(2, -2))}
        </strong>
      );
    } else if (tok.startsWith("`") && tok.endsWith("`")) {
      nodes.push(
        <code
          key={key++}
          className="px-1 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-color)] font-mono text-[0.92em] text-[var(--text-primary)] break-all"
        >
          {tok.slice(1, -1)}
        </code>
      );
    } else {
      const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(tok);
      if (link) {
        nodes.push(
          <span key={key++} className="text-[var(--accent)] font-medium" title={link[2]}>
            {link[1]}
          </span>
        );
      }
    }
    lastIndex = match.index + tok.length;
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

const BULLET_RE = /^[-*]\s+/;
const HEADING_RE = /^(#{1,3})\s+(.+)$/;

export const MarkdownNotes: React.FC<Props> = ({
  content,
  emptyLabel = "(No release notes provided)",
  className = "",
  compact = false,
}) => {
  const trimmed = (content || "").trim();
  const body = compact ? "text-[11.5px]" : "text-[12px]";
  if (!trimmed) {
    return <p className={`${body} text-[var(--text-muted)]`}>{emptyLabel}</p>;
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

    const headingMatch = HEADING_RE.exec(line);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const cls =
        level === 1
          ? `${compact ? "text-[13px]" : "text-[14px]"} font-bold text-[var(--text-primary)] tracking-tight`
          : level === 2
            ? `${compact ? "text-[12.5px]" : "text-[13px]"} font-bold text-[var(--text-primary)] tracking-tight`
            : `${compact ? "text-[11px]" : "text-[11.5px]"} font-bold uppercase tracking-wide text-[var(--text-muted)] pt-1`;
      blocks.push(
        <div key={key++} className={cls}>
          {renderInline(headingMatch[2])}
        </div>
      );
      i += 1;
      continue;
    }

    if (line.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={key++}
          className={`pl-2.5 py-1 border-l-2 border-[var(--accent)] bg-[var(--bg-subtle)]/60 rounded-r-md ${
            compact ? "text-[11px]" : "text-[11.5px]"
          } leading-relaxed text-[var(--text-secondary)] space-y-0.5`}
        >
          {quoteLines.map((ql, idx) => (
            <p key={idx}>{renderInline(ql)}</p>
          ))}
        </blockquote>
      );
      continue;
    }

    if (BULLET_RE.test(line)) {
      // Each item: its first line plus indented continuation paragraphs (blank lines allowed in between).
      const items: string[][] = [];
      while (i < lines.length) {
        const cur = lines[i];
        if (BULLET_RE.test(cur.trim()) && !/^\s{2,}/.test(cur)) {
          items.push([cur.trim().replace(BULLET_RE, "")]);
          i += 1;
          continue;
        }
        if (items.length && /^\s+\S/.test(cur)) {
          const item = items[items.length - 1];
          const prevBlank = i > 0 && lines[i - 1].trim() === "";
          if (prevBlank || item.length === 1) item.push(cur.trim());
          else item[item.length - 1] += ` ${cur.trim()}`;
          i += 1;
          continue;
        }
        // A blank line only continues the list if an indented line or another bullet follows.
        if (cur.trim() === "" && i + 1 < lines.length && /^(\s+\S|[-*]\s+)/.test(lines[i + 1])) {
          i += 1;
          continue;
        }
        break;
      }
      blocks.push(
        <ul
          key={key++}
          className={`list-disc pl-4 space-y-1 ${body} leading-relaxed text-[var(--text-secondary)]`}
        >
          {items.map((parts, idx) => (
            <li key={idx} className="break-words">
              {renderInline(parts[0])}
              {parts.slice(1).map((p, j) => (
                <p key={j} className="mt-0.5 text-[var(--text-muted)]">
                  {renderInline(p)}
                </p>
              ))}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !HEADING_RE.test(lines[i].trim()) &&
      !lines[i].trim().startsWith(">") &&
      !BULLET_RE.test(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push(
      <p key={key++} className={`${body} leading-relaxed text-[var(--text-secondary)] break-words`}>
        {renderInline(paraLines.join(" "))}
      </p>
    );
  }

  return <div className={`${compact ? "space-y-1.5" : "space-y-2"} ${className}`}>{blocks}</div>;
};
