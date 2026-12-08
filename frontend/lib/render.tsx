'use client';

import katex from 'katex';
import type { ReactNode } from 'react';

/** A highlighted character range in a section's raw text. */
export type Mark = { start: number; end: number; kind: 'copy' | 'para' | 'rewrite'; title?: string; id?: string };

type Token = { start: number; end: number; kind: 'text' | 'bold' | 'math' | 'cite'; text: string; textStart: number };

const INLINE = /\*\*(.+?)\*\*|\$\$(.+?)\$\$|\$([^$\n]+?)\$|\[\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*\]/g;

function tokenize(text: string, offset: number): Token[] {
  const out: Token[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const i = m.index!;
    if (i > last) out.push({ start: offset + last, end: offset + i, kind: 'text', text: text.slice(last, i), textStart: offset + last });
    if (m[1] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'bold', text: m[1], textStart: offset + i + 2 });
    else if (m[2] !== undefined || m[3] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'math', text: m[2] ?? m[3], textStart: offset + i });
    else out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'cite', text: m[0], textStart: offset + i });
    last = i + m[0].length;
  }
  if (last < text.length) out.push({ start: offset + last, end: offset + text.length, kind: 'text', text: text.slice(last), textStart: offset + last });
  return out;
}

function mathHtml(tex: string) {
  try { return katex.renderToString(tex, { throwOnError: false, output: 'html' }); } catch { return tex; }
}

const markClass = (k: Mark['kind']) => (k === 'copy' ? 'mark-copy' : k === 'para' ? 'mark-para' : 'mark-rewrite');

/** Inline nodes for [start, end) of `content`, with formatting and marks applied. */
function inline(content: string, start: number, end: number, marks: Mark[], keyBase: string): ReactNode[] {
  const tokens = tokenize(content.slice(start, end), start);
  const nodes: ReactNode[] = [];
  let k = 0;
  for (const tok of tokens) {
    if (tok.kind === 'math') {
      const m = marks.find((mk) => mk.start < tok.end && mk.end > tok.start);
      nodes.push(<span key={`${keyBase}-${k++}`} className={m ? markClass(m.kind) : undefined} title={m?.title} dangerouslySetInnerHTML={{ __html: mathHtml(tok.text) }} />);
      continue;
    }
    if (tok.kind === 'cite') {
      const m = marks.find((mk) => mk.start < tok.end && mk.end > tok.start);
      nodes.push(<span key={`${keyBase}-${k++}`} className={`cite ${m ? markClass(m.kind) : ''}`} title={m?.title}>{tok.text}</span>);
      continue;
    }
    // Split text / bold tokens at mark boundaries (positions in visible text).
    const visStart = tok.textStart, visEnd = tok.textStart + tok.text.length;
    const cuts = new Set([visStart, visEnd]);
    for (const m of marks) {
      if (m.start > visStart && m.start < visEnd) cuts.add(m.start);
      if (m.end > visStart && m.end < visEnd) cuts.add(m.end);
    }
    const points = [...cuts].sort((a, b) => a - b);
    for (let i = 0; i < points.length - 1; i++) {
      const a = points[i], b = points[i + 1];
      const piece = tok.text.slice(a - visStart, b - visStart);
      if (!piece) continue;
      const m = marks.find((mk) => mk.start <= a && mk.end >= b);
      const el = tok.kind === 'bold' ? <strong>{piece}</strong> : piece;
      nodes.push(m
        ? <span key={`${keyBase}-${k++}`} className={markClass(m.kind)} title={m.title} data-mark={m.id}>{el}</span>
        : <span key={`${keyBase}-${k++}`}>{el}</span>);
    }
  }
  return nodes;
}

const LIST_ITEM = /^\s*(?:[-*•]|\d+[.)])\s+/;
const HEADING = /^\s*(?:#{2,4}\s+(.+)|([A-H])\.\s+([A-Z][^.\n]{2,80}))\s*$/;
const FIGURE = /^\s*\*{0,2}\[IMAGE SUGGESTION:\s*(.+?)\]\*{0,2}\s*$/i;

/** Block-level rendering of a section's raw text. */
export function renderSection(content: string, marks: Mark[] = [], keyBase = 's'): ReactNode[] {
  const out: ReactNode[] = [];
  const blocks: { start: number; end: number }[] = [];
  const re = /\n\s*\n/g;
  let last = 0;
  for (const m of content.matchAll(re)) { blocks.push({ start: last, end: m.index! }); last = m.index! + m[0].length; }
  blocks.push({ start: last, end: content.length });

  let fig = 0;
  blocks.forEach((b, bi) => {
    const text = content.slice(b.start, b.end);
    if (!text.trim()) return;
    const lines: { start: number; end: number; text: string }[] = [];
    let pos = b.start;
    for (const line of text.split('\n')) { lines.push({ start: pos, end: pos + line.length, text: line }); pos += line.length + 1; }

    // A block made of list items (possibly with a lead-in line).
    if (lines.length > 1 && lines.slice(1).every((l) => LIST_ITEM.test(l.text) || !l.text.trim())) {
      const lead = LIST_ITEM.test(lines[0].text) ? null : lines[0];
      const items = (lead ? lines.slice(1) : lines).filter((l) => l.text.trim());
      const ordered = /^\s*\d/.test(items[0]?.text ?? '');
      if (lead) out.push(<p key={`${keyBase}-${bi}-lead`}>{inline(content, lead.start, lead.end, marks, `${keyBase}-${bi}-l`)}</p>);
      const List = ordered ? 'ol' : 'ul';
      out.push(
        <List key={`${keyBase}-${bi}`}>
          {items.map((l, li) => {
            const strip = l.text.match(LIST_ITEM)![0].length;
            return <li key={li}>{inline(content, l.start + strip, l.end, marks, `${keyBase}-${bi}-${li}`)}</li>;
          })}
        </List>,
      );
      return;
    }

    lines.forEach((l, li) => {
      if (!l.text.trim()) return;
      const f = l.text.match(FIGURE);
      if (f) {
        fig += 1;
        out.push(
          <figure key={`${keyBase}-${bi}-${li}`} className="my-5 rounded-lg border border-dashed border-[#8176AF]/40 bg-[#8176AF]/[0.05] px-5 py-6 text-center font-sans text-[12.5px] text-[#5f5490]">
            <span className="mb-1 block font-mono text-[10.5px] uppercase tracking-wider">Figure placeholder {fig}</span>{f[1]}
          </figure>,
        );
        return;
      }
      const h = l.text.match(HEADING);
      if (h && lines.length <= 2) {
        out.push(<h4 key={`${keyBase}-${bi}-${li}`} className="mb-2 mt-4 font-read text-[16px] italic text-[#2c2740]">{h[1] ?? `${h[2]}. ${h[3]}`}</h4>);
        return;
      }
      if (LIST_ITEM.test(l.text)) {
        const strip = l.text.match(LIST_ITEM)![0].length;
        out.push(<ul key={`${keyBase}-${bi}-${li}`}><li>{inline(content, l.start + strip, l.end, marks, `${keyBase}-${bi}-${li}`)}</li></ul>);
        return;
      }
      out.push(<p key={`${keyBase}-${bi}-${li}`}>{inline(content, l.start, l.end, marks, `${keyBase}-${bi}-${li}`)}</p>);
    });
  });
  return out;
}

/** Strip the light markdown the generator emits, for plain-text exports. */
export function plain(text: string) {
  return text.replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{2,4}\s+/gm, '').trim();
}
