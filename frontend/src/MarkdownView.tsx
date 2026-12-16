import { Fragment, useMemo, useState, type ReactNode } from "react";
import { Check, Copy, FileCode2 } from "lucide-react";

type Props = {
  markdown: string;
  onUseExampleCode?: (code: string, name: string) => void;
};

type Block =
  | { type: "heading"; level: 1 | 2 | 3 | 4; text: string }
  | { type: "hr" }
  | { type: "blockquote"; lines: string[] }
  | { type: "code"; lang: string; exampleName?: string; code: string }
  | { type: "math"; expr: string }
  | { type: "table"; headers: string[]; rows: string[][] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "paragraph"; text: string };

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells: string[] = [];
  let cur = "";
  for (let i = 0; i < trimmed.length; i += 1) {
    if (trimmed[i] === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
      cur += "|";
      i += 1;
    } else if (trimmed[i] === "|") {
      cells.push(cur.trim());
      cur = "";
    } else {
      cur += trimmed[i];
    }
  }
  cells.push(cur.trim());
  return cells;
}

function isTableSeparator(line: string): boolean {
  const t = line.trim();
  if (!t.includes("-")) return false;
  return /^\|?[\s:|\-]+\|?$/.test(t);
}

function parseBlocks(md: string): Block[] {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    const fence = trimmed.match(/^```(.*)$/);
    if (fence) {
      const info = fence[1].trim();
      const parts = info.split(/\s+/);
      const lang = parts[0] || "";
      let exampleName: string | undefined;
      for (const part of parts.slice(1)) {
        const m = part.match(/^strategy-example:([A-Za-z0-9_\-]+)$/);
        if (m) exampleName = m[1];
      }
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push({ type: "code", lang, exampleName, code: codeLines.join("\n") });
      continue;
    }

    // Display math $$...$$
    if (trimmed.startsWith("$$")) {
      if (trimmed.endsWith("$$") && trimmed.length > 4) {
        blocks.push({ type: "math", expr: trimmed.slice(2, -2).trim() });
        i += 1;
        continue;
      }
      const mathLines: string[] = [trimmed.slice(2)];
      i += 1;
      while (i < lines.length && !lines[i].trim().endsWith("$$")) {
        mathLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) {
        mathLines.push(lines[i].trim().slice(0, -2));
        i += 1;
      }
      blocks.push({ type: "math", expr: mathLines.join(" ").trim() });
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Heading
    const hm = raw.match(/^(#{1,4})\s+(.+)$/);
    if (hm) {
      blocks.push({
        type: "heading",
        level: hm[1].length as 1 | 2 | 3 | 4,
        text: hm[2].trim(),
      });
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const qLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        qLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "blockquote", lines: qLines });
      continue;
    }

    // GFM Table
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(raw);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Unordered list
    if (/^\s*[-*]\s+/.test(raw)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const first = lines[i].replace(/^\s*[-*]\s+/, "").trim();
        const itemLines = [first];
        i += 1;
        while (
          i < lines.length &&
          lines[i].trim() &&
          !/^\s*[-*]\s+/.test(lines[i]) &&
          !/^\s*\d+\.\s+/.test(lines[i]) &&
          !/^(#{1,4}\s|```|>|---|\$\$)/.test(lines[i].trim())
        ) {
          itemLines.push(lines[i].trim());
          i += 1;
        }
        items.push(itemLines.join(" "));
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(raw)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const first = lines[i].replace(/^\s*\d+\.\s+/, "").trim();
        const itemLines = [first];
        i += 1;
        while (
          i < lines.length &&
          lines[i].trim() &&
          !/^\s*\d+\.\s+/.test(lines[i]) &&
          !/^\s*[-*]\s+/.test(lines[i]) &&
          !/^(#{1,4}\s|```|>|---|\$\$)/.test(lines[i].trim())
        ) {
          itemLines.push(lines[i].trim());
          i += 1;
        }
        items.push(itemLines.join(" "));
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph
    const pLines: string[] = [trimmed];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4}\s|```|>|---|\$\$|\s*[-*]\s+|\s*\d+\.\s+)/.test(lines[i]) &&
      !(lines[i].includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      pLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push({ type: "paragraph", text: pLines.join(" ") });
  }

  return blocks;
}

function cleanMathExpr(expr: string): string {
  return expr
    .replace(/\\text\{([^}]*)\}/g, "$1")
    .replace(/\\texttt\{([^}]*)\}/g, "$1")
    .replace(/\\;|\\,|\\quad/g, " ")
    .replace(/\\$/g, "$")
    .replace(/\\\$/g, "$")
    .replace(/\s+/g, " ")
    .trim();
}

function renderInline(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let keyIdx = 0;

  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) {
      nodes.push(<Fragment key={`t-${keyIdx++}`}>{text.slice(last, m.index)}</Fragment>);
    }
    const tok = m[0];
    if (tok.startsWith("`") && tok.endsWith("`")) {
      nodes.push(<code key={`c-${keyIdx++}`}>{tok.slice(1, -1)}</code>);
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      nodes.push(<strong key={`b-${keyIdx++}`}>{renderInline(tok.slice(2, -2))}</strong>);
    } else if (tok.startsWith("[")) {
      const lm = tok.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (lm) {
        const [, label, href] = lm;
        if (/^https?:\/\//i.test(href)) {
          nodes.push(
            <a key={`a-${keyIdx++}`} href={href} target="_blank" rel="noreferrer">
              {label}
            </a>,
          );
        } else {
          nodes.push(
            <span key={`ref-${keyIdx++}`} className="md-doc-ref">
              {label}
            </span>,
          );
        }
      }
    }
    last = m.index + tok.length;
  }

  if (last < text.length) {
    nodes.push(<Fragment key={`tail-${keyIdx++}`}>{text.slice(last)}</Fragment>);
  }
  return nodes;
}

export default function MarkdownView({ markdown, onUseExampleCode }: Props) {
  const blocks = useMemo(() => parseBlocks(markdown), [markdown]);
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);

  const handleCopy = async (code: string, idx: number) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedIdx(idx);
      window.setTimeout(() => setCopiedIdx((cur) => (cur === idx ? null : cur)), 1800);
    } catch {
      // ignore clipboard errors in restricted environments
    }
  };

  return (
    <div className="md-doc">
      {blocks.map((b, idx) => {
        if (b.type === "hr") return <hr key={idx} className="md-hr" />;
        if (b.type === "heading") {
          const children = renderInline(b.text);
          if (b.level === 1) return <h1 key={idx}>{children}</h1>;
          if (b.level === 2) return <h2 key={idx}>{children}</h2>;
          if (b.level === 3) return <h3 key={idx}>{children}</h3>;
          return <h4 key={idx}>{children}</h4>;
        }
        if (b.type === "blockquote") {
          return (
            <blockquote key={idx} className="md-quote">
              {b.lines.map((ln, li) => (
                <p key={li}>{renderInline(ln)}</p>
              ))}
            </blockquote>
          );
        }
        if (b.type === "math") {
          return (
            <div key={idx} className="md-math-box tabular">
              {cleanMathExpr(b.expr)}
            </div>
          );
        }
        if (b.type === "code") {
          return (
            <div key={idx} className="md-code-block">
              <div className="md-code-bar">
                <span className="md-code-lang">
                  {b.exampleName ? `${b.lang || "python"} · 示例：${b.exampleName}` : b.lang || "code"}
                </span>
                <div className="md-code-actions">
                  {b.exampleName && onUseExampleCode && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={() => onUseExampleCode(b.code, `${b.exampleName}.py`)}
                    >
                      <FileCode2 size={12} aria-hidden="true" />
                      <span>载入编辑器</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className="bt-link-btn"
                    onClick={() => void handleCopy(b.code, idx)}
                  >
                    {copiedIdx === idx ? (
                      <>
                        <Check size={12} aria-hidden="true" />
                        <span>已复制</span>
                      </>
                    ) : (
                      <>
                        <Copy size={12} aria-hidden="true" />
                        <span>复制代码</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
              <pre>
                <code>{b.code}</code>
              </pre>
            </div>
          );
        }
        if (b.type === "table") {
          return (
            <div key={idx} className="md-table-wrap">
              <table className="md-table tabular">
                <thead>
                  <tr>
                    {b.headers.map((h, hi) => (
                      <th key={hi}>{renderInline(h)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {b.rows.map((row, ri) => (
                    <tr key={ri}>
                      {b.headers.map((_, ci) => (
                        <td key={ci}>{renderInline(row[ci] ?? "")}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (b.type === "ul") {
          return (
            <ul key={idx} className="md-list">
              {b.items.map((it, ii) => (
                <li key={ii}>{renderInline(it)}</li>
              ))}
            </ul>
          );
        }
        if (b.type === "ol") {
          return (
            <ol key={idx} className="md-list ordered">
              {b.items.map((it, ii) => (
                <li key={ii}>{renderInline(it)}</li>
              ))}
            </ol>
          );
        }
        return <p key={idx}>{renderInline(b.text)}</p>;
      })}
    </div>
  );
}
