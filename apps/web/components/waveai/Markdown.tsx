"use client";
import { Fragment, type ReactNode } from "react";

/** Minimal, safe Markdown for WaveAI replies: paragraphs, bullets, tables, fenced code, **bold** and `code`.
 *  Renders React nodes only (never raw HTML), so model output cannot inject markup. */
export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      blocks.push(
        <pre key={key++} className="num my-2 max-h-72 overflow-auto rounded-xl border border-line/60 bg-bg/70 p-3 text-[11.5px] leading-relaxed" aria-label={lang ? `${lang} code` : "code"}>
          <code>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        const cells = lines[i].trim().slice(1, -1).split("|").map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) rows.push(cells);
        i++;
      }
      const [head, ...body] = rows;
      if (!head) continue;
      blocks.push(
        <div key={key++} className="my-2 overflow-x-auto rounded-xl border border-line/60">
          <table className="w-full text-xs">
            <thead className="bg-raised/60"><tr>{head.map((c, j) => <th key={j} scope="col" className="whitespace-nowrap px-3 py-2 text-left font-medium text-subtle">{inline(c)}</th>)}</tr></thead>
            <tbody>{body.map((r, ri) => <tr key={ri} className="border-t border-line/50">{r.map((c, j) => <td key={j} className="num whitespace-nowrap px-3 py-1.5">{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^\s*[-*] /.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*] /.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*] /, ""));
      blocks.push(<ul key={key++} className="my-1.5 space-y-1 pl-1">{items.map((it, j) => (
        <li key={j} className="flex gap-2"><span aria-hidden className="mt-[0.55em] h-1 w-1 shrink-0 rounded-full bg-accent/70" /><span className="min-w-0">{inline(it)}</span></li>
      ))}</ul>);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !lines[i].startsWith("```") && !/^\s*[-*] /.test(lines[i]) && !/^\s*\|.*\|\s*$/.test(lines[i])) para.push(lines[i++]);
    blocks.push(<p key={key++} className="my-1.5">{para.map((p, j) => <Fragment key={j}>{j > 0 && <br />}{inline(p)}</Fragment>)}</p>);
  }
  return <div className="text-sm leading-relaxed [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">{blocks}</div>;
}

function inline(s: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const t = m[0];
    out.push(t.startsWith("**")
      ? <strong key={k++} className="font-semibold text-fg">{t.slice(2, -2)}</strong>
      : <code key={k++} className="num rounded-md border border-line/60 bg-raised/70 px-1 py-px text-[0.85em]">{t.slice(1, -1)}</code>);
    last = m.index + t.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}
