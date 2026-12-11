'use client';

import katex from 'katex';
import type { ReactNode } from 'react';
import { FLOAT_LINE, captionText, floatLabel, isSentenceStart, roman, type Numbers } from './figures';
import type { FigureItem, FormattingMode } from './types';

/** What the renderer needs to draw Model III's figures and tables. */
export type FloatCtx = { items: Map<string, FigureItem>; numbers: Numbers; mode: FormattingMode };

/** A highlighted character range in a section's raw text. */
export type Mark = { start: number; end: number; kind: 'copy' | 'para' | 'rewrite'; title?: string; id?: string };

type Token = { start: number; end: number; kind: 'text' | 'bold' | 'italic' | 'code' | 'math' | 'cite' | 'ref'; text: string; textStart: number };

const INLINE = /\*\*(.+?)\*\*|\$\$(.+?)\$\$|\$([^$\n]+?)\$|\[\[ref:([a-z][a-z0-9_]{0,23})\]\]|(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![*\w])|`([^`\n]+)`|\[\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*\]/g;

function tokenize(text: string, offset: number): Token[] {
  const out: Token[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const i = m.index!;
    if (i > last) out.push({ start: offset + last, end: offset + i, kind: 'text', text: text.slice(last, i), textStart: offset + last });
    if (m[1] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'bold', text: m[1], textStart: offset + i + 2 });
    else if (m[2] !== undefined || m[3] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'math', text: m[2] ?? m[3], textStart: offset + i });
    else if (m[4] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'ref', text: m[4], textStart: offset + i });
    else if (m[5] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'italic', text: m[5], textStart: offset + i + 1 });
    else if (m[6] !== undefined) out.push({ start: offset + i, end: offset + i + m[0].length, kind: 'code', text: m[6], textStart: offset + i + 1 });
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
function inline(content: string, start: number, end: number, marks: Mark[], keyBase: string, ctx?: FloatCtx): ReactNode[] {
  const tokens = tokenize(content.slice(start, end), start);
  const nodes: ReactNode[] = [];
  let k = 0;
  for (const tok of tokens) {
    if (tok.kind === 'ref') {
      const info = ctx?.numbers[tok.text];
      const m = marks.find((mk) => mk.start < tok.end && mk.end > tok.start);
      const label = info
        ? floatLabel(info.kind, info.number, ctx!.mode, true, isSentenceStart(content, tok.start))
        : tok.text.startsWith('tab') ? 'Table ?' : 'Fig. ?';
      nodes.push(
        <a key={`${keyBase}-${k++}`} href={info ? `#float-${tok.text}` : undefined}
          className={`float-ref ${info ? '' : 'float-ref-missing'} ${m ? markClass(m.kind) : ''}`}
          title={info ? undefined : 'This figure or table is not in the paper'}>{label}</a>,
      );
      continue;
    }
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
    if (tok.kind === 'code') {
      nodes.push(<code key={`${keyBase}-${k++}`} className="rounded bg-black/[0.05] px-1 font-mono text-[0.86em]">{tok.text}</code>);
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
      const el = tok.kind === 'bold' ? <strong>{piece}</strong> : tok.kind === 'italic' ? <em>{piece}</em> : piece;
      nodes.push(m
        ? <span key={`${keyBase}-${k++}`} className={markClass(m.kind)} title={m.title} data-mark={m.id}>{el}</span>
        : <span key={`${keyBase}-${k++}`}>{el}</span>);
    }
  }
  return nodes;
}

const LIST_ITEM = /^\s*(?:[-*•]|\d+[.)])\s+/;
const HEADING = /^\s*(?:#{1,4}\s+(.+)|([A-H])\.\s+([A-Z][^.\n]{2,80})|\d{1,2}(?:\.\d{1,2})+\.?\s+([A-Z][^\n]{2,80}))\s*$/;
const FIGURE = /^\s*\*{0,2}\[IMAGE SUGGESTION:\s*(.+?)\]\*{0,2}\s*$/i;
/** A markdown rule or setext underline: dropped (core/figures/blocks.py does the same for the PDF). */
const RULE = /^\s*([-=_*~])(?:\s*\1){2,}\s*$/;
/** A display equation on one line, optionally numbered: $$ ... $$ (3) */
const DISPLAY_LINE = /^\s*(?:\$\$(.+?)\$\$|\\\[(.+?)\\\])\s*(?:\(\d{1,3}\))?\s*[.,]?\s*$/;
const MATH_SPAN = 40;

/** Display math starting at lines[i]: one line, or "$$", "\begin{aligned}", rows, "\end{aligned}", "$$". */
function displayMath(lines: { text: string }[], i: number): { tex: string; last: number } | null {
  const first = lines[i].text;
  const one = first.match(DISPLAY_LINE);
  if (one) return { tex: (one[1] ?? one[2]).trim(), last: i };
  const t = first.trim();
  const closer = t.startsWith('$$') ? '$$' : t.startsWith('\\[') ? '\\]' : null;
  if (!closer) return null;
  const parts = [t.slice(2)];
  for (let j = i + 1; j < Math.min(lines.length, i + MATH_SPAN); j++) {
    const at = lines[j].text.indexOf(closer);
    if (at >= 0) {
      parts.push(lines[j].text.slice(0, at));
      const tex = parts.join('\n').trim();
      return tex ? { tex, last: j } : null;
    }
    parts.push(lines[j].text);
  }
  return null;
}

/** A short line underlined with === or --- (a setext heading). */
function isSetext(line: string, next: string | undefined) {
  const t = line.trim();
  return !!next && RULE.test(next) && '=-'.includes(next.trim()[0]) && t.split(/\s+/).length <= 12
    && !/[.;:,]$/.test(t) && !LIST_ITEM.test(line);
}

function TableFloat({ item, ctx }: { item: FigureItem; ctx: FloatCtx }) {
  const t = item.table!;
  const info = ctx.numbers[item.id];
  const ieee = ctx.mode === 'IEEE';
  const numeric = t.columns.map((_, j) => j > 0 && t.rows.every((r) => !r[j] || /^[-+]?[\d.,]+%?$|^n\/?a$|^[-–]$/i.test(r[j].trim())));
  return (
    <figure id={`float-${item.id}`} className={`float-table ${ieee ? 'float-ieee' : 'float-lncs'}`}>
      <figcaption>
        {ieee && info
          ? <><span className="float-tag">TABLE {roman(info.number)}</span><span className="block">{item.caption.trim().replace(/\.$/, '')}</span></>
          : <><span className="font-semibold">{info ? `Table ${info.number}.` : ''}</span> {item.caption.trim().replace(/\.?$/, '.')}</>}
      </figcaption>
      <div className="overflow-x-auto">
        <table>
          <thead><tr>{t.columns.map((c, j) => <th key={j} className={numeric[j] ? 'text-center' : 'text-left'}>{c}</th>)}</tr></thead>
          <tbody>{t.rows.map((r, i) => <tr key={i}>{t.columns.map((_, j) => <td key={j} className={numeric[j] ? 'text-center tabular-nums' : 'text-left'}>{r[j] ?? ''}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </figure>
  );
}

function FigureFloat({ item, ctx }: { item: FigureItem; ctx: FloatCtx }) {
  const info = ctx.numbers[item.id];
  return (
    <figure id={`float-${item.id}`} className="float-figure">
      {item.svg
        // The SVG is drawn by the server (core/figures/flowchart.py), with every label XML-escaped.
        ? <div className="float-svg" dangerouslySetInnerHTML={{ __html: item.svg }} />
        : <div className="rounded border border-dashed border-[#8176AF]/40 px-4 py-8 text-center font-sans text-[12px] text-[#5f5490]">{item.caption}</div>}
      <figcaption>{captionText(item, info, ctx.mode)}</figcaption>
    </figure>
  );
}

/** One float, or a small note when the marker names something that no longer exists. */
function Float({ id, ctx, keyBase }: { id: string; ctx?: FloatCtx; keyBase: string }) {
  const item = ctx?.items.get(id);
  if (!item || !ctx) {
    return <p key={keyBase} className="float-missing">[{id}: figure not found; the typeset PDF leaves it out]</p>;
  }
  return item.kind === 'table' && item.table ? <TableFloat item={item} ctx={ctx} /> : <FigureFloat item={item} ctx={ctx} />;
}

/** Block-level rendering of a section's raw text. */
export function renderSection(content: string, marks: Mark[] = [], keyBase = 's', ctx?: FloatCtx): ReactNode[] {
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
      if (lead) out.push(<p key={`${keyBase}-${bi}-lead`}>{inline(content, lead.start, lead.end, marks, `${keyBase}-${bi}-l`, ctx)}</p>);
      const List = ordered ? 'ol' : 'ul';
      out.push(
        <List key={`${keyBase}-${bi}`}>
          {items.map((l, li) => {
            const strip = l.text.match(LIST_ITEM)![0].length;
            return <li key={li}>{inline(content, l.start + strip, l.end, marks, `${keyBase}-${bi}-${li}`, ctx)}</li>;
          })}
        </List>,
      );
      return;
    }

    for (let li = 0; li < lines.length; li++) {
      const l = lines[li];
      if (!l.text.trim() || RULE.test(l.text)) continue;
      const dm = displayMath(lines, li);
      if (dm) {
        // Inline mode in \displaystyle: KaTeX can then break a long equation after a relation or
        // operator, where display mode would overflow a 340px IEEE column.
        out.push(<div key={`${keyBase}-${bi}-${li}`} className="math-display" dangerouslySetInnerHTML={{ __html: mathHtml(`\\displaystyle ${dm.tex}`) }} />);
        li = dm.last;
        continue;
      }
      if (isSetext(l.text, lines[li + 1]?.text)) {
        out.push(<h4 key={`${keyBase}-${bi}-${li}`} className="mb-2 mt-4 font-read text-[16px] italic text-[#2c2740]">{l.text.trim().replace(/^#+\s*/, '').replace(/\*+/g, '')}</h4>);
        li += 1;
        continue;
      }
      const fl = l.text.match(FLOAT_LINE);
      if (fl) {
        out.push(<Float key={`${keyBase}-${bi}-${li}`} id={fl[2]} ctx={ctx} keyBase={`${keyBase}-${bi}-${li}`} />);
        continue;
      }
      const f = l.text.match(FIGURE);
      if (f) {
        fig += 1;
        out.push(
          <figure key={`${keyBase}-${bi}-${li}`} className="my-5 rounded-lg border border-dashed border-[#8176AF]/40 bg-[#8176AF]/[0.05] px-5 py-6 text-center font-sans text-[12.5px] text-[#5f5490]">
            <span className="mb-1 block font-mono text-[10.5px] uppercase tracking-wider">Figure placeholder {fig}</span>{f[1]}
          </figure>,
        );
        continue;
      }
      const h = l.text.match(HEADING);
      if (h && lines.length <= 2) {
        out.push(<h4 key={`${keyBase}-${bi}-${li}`} className="mb-2 mt-4 font-read text-[16px] italic text-[#2c2740]">{h[1] ?? h[4] ?? `${h[2]}. ${h[3]}`}</h4>);
        continue;
      }
      if (LIST_ITEM.test(l.text)) {
        const strip = l.text.match(LIST_ITEM)![0].length;
        out.push(<ul key={`${keyBase}-${bi}-${li}`}><li>{inline(content, l.start + strip, l.end, marks, `${keyBase}-${bi}-${li}`, ctx)}</li></ul>);
        continue;
      }
      out.push(<p key={`${keyBase}-${bi}-${li}`}>{inline(content, l.start, l.end, marks, `${keyBase}-${bi}-${li}`, ctx)}</p>);
    }
  });
  return out;
}

/** Strip the light markdown the generator emits, for plain-text exports. */
export function plain(text: string) {
  return text.replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#{1,4}\s+/gm, '').trim();
}
