/**
 * Figure and table markers in section text: the same rules as
 * rag_service/core/figures/markers.py (keep the two in step).
 *
 *   [[FIGURE fig1]] / [[TABLE tab1]]  on a line of their own: where the float goes
 *   [[ref:fig1]]                      inline: where the text refers to it
 *
 * Numbers are never stored: floats are numbered by where they stand in the
 * text, so IEEE gives Fig. 1 / Table I and Springer Fig. 1 / Table 1.
 */
import type { FigureItem, FormattingMode } from './types';

export const FLOAT_LINE = /^\s*\[\[(FIGURE|TABLE)\s+([a-z][a-z0-9_]{0,23})\]\]\s*$/;
const FLOAT_ANY = /\[\[(FIGURE|TABLE)\s+([a-z][a-z0-9_]{0,23})\]\]/g;
const REF = /\[\[ref:([a-z][a-z0-9_]{0,23})\]\]/g;
const LEGACY_IMAGE = /\*{0,2}[ \t]*`?\[[ \t]*IMAGE\s+SUGGESTION\s*:\s*([^\]\n]+?)\]`?[ \t]*\*{0,2}/gi;

export type FloatNumber = { kind: 'figure' | 'table'; number: number; section_key: string; pos: [number, number, number] };
export type Numbers = Record<string, FloatNumber>;

const ROMAN: [number, string][] = [[1000, 'M'], [900, 'CM'], [500, 'D'], [400, 'CD'], [100, 'C'], [90, 'XC'],
  [50, 'L'], [40, 'XL'], [10, 'X'], [9, 'IX'], [5, 'V'], [4, 'IV'], [1, 'I']];

export function roman(n: number) {
  let out = '';
  for (const [v, s] of ROMAN) while (n >= v) { out += s; n -= v; }
  return out;
}

const cmp = (a: number[], b: number[]) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2];

/** Number the floats in reading order. sections: [section_key, content] in display order. */
export function numberFloats(sections: [string, string | null][], items: FigureItem[]): Numbers {
  const known = new Map(items.map((it) => [it.id, it]));
  const where = new Map<string, { pos: [number, number, number]; key: string }>();
  sections.forEach(([key, content], si) => {
    for (const m of (content ?? '').matchAll(FLOAT_ANY)) {
      if (known.has(m[2]) && !where.has(m[2])) where.set(m[2], { pos: [si, m.index!, 0], key });
    }
  });
  sections.forEach(([key, content], si) => {
    const text = content ?? '';
    for (const m of text.matchAll(REF)) {
      if (known.has(m[1]) && !where.has(m[1])) {
        const end = text.indexOf('\n', m.index! + m[0].length);
        where.set(m[1], { pos: [si, end < 0 ? text.length : end, 1], key });
      }
    }
  });
  const counters = { figure: 0, table: 0 };
  const out: Numbers = {};
  [...where.entries()].sort((a, b) => cmp(a[1].pos, b[1].pos)).forEach(([id, w]) => {
    const kind = known.get(id)!.kind;
    counters[kind] += 1;
    out[id] = { kind, number: counters[kind], section_key: w.key, pos: w.pos };
  });
  return out;
}

/** 'Fig. 3', 'Table IV' (IEEE text), 'TABLE IV' (IEEE caption), 'Table 4' / 'Figure 4' (Springer). */
export function floatLabel(kind: 'figure' | 'table', n: number, mode: FormattingMode, inText = true, sentenceStart = false) {
  if (kind === 'figure') return sentenceStart && mode !== 'IEEE' ? `Figure ${n}` : `Fig. ${n}`;
  if (mode === 'IEEE') return `${inText ? 'Table' : 'TABLE'} ${roman(n)}`;
  return `Table ${n}`;
}

const SENTENCE_START = /(?:^|[.!?]["”')\]]?\s+|\n\s*)$/;

export function isSentenceStart(text: string, at: number) {
  return at === 0 || SENTENCE_START.test(text.slice(Math.max(0, at - 4), at));
}

/** Text with [[ref:id]] replaced by labels and markers removed (plain exports). */
export function resolveRefs(text: string, numbers: Numbers, mode: FormattingMode) {
  return (text ?? '').replace(REF, (m, id: string, at: number, whole: string) => {
    const info = numbers[id];
    if (!info) return id.startsWith('tab') ? 'Table ?' : 'Fig. ?';
    return floatLabel(info.kind, info.number, mode, true, isSentenceStart(whole, at));
  });
}

/** Caption line for a float, e.g. "Fig. 2. Workflow of the proposed approach." */
export function captionText(item: FigureItem, info: FloatNumber | undefined, mode: FormattingMode) {
  const cap = item.caption.trim().replace(/\.?$/, '.');
  if (!info) return cap;
  if (item.kind === 'table' && mode === 'IEEE') return `TABLE ${roman(info.number)}. ${cap}`;
  return `${floatLabel(item.kind, info.number, mode, false)}. ${cap}`;
}

export function stripLegacy(text: string) {
  return (text ?? '').replace(LEGACY_IMAGE, '').replace(/\n{3,}/g, '\n\n');
}

/** Paper text for Markdown/DOCX: markers become caption paragraphs, refs become labels. */
export function exportText(text: string, items: FigureItem[], numbers: Numbers, mode: FormattingMode) {
  const byId = new Map(items.map((it) => [it.id, it]));
  const lines = stripLegacy(text).split('\n').map((line) => {
    const m = line.match(FLOAT_LINE);
    if (!m) return line;
    const it = byId.get(m[2]);
    if (!it || !numbers[it.id]) return '';
    const cap = captionText(it, numbers[it.id], mode);
    if (it.kind === 'table' && it.table) {
      const head = `| ${it.table.columns.join(' | ')} |`;
      const rule = `| ${it.table.columns.map(() => '---').join(' | ')} |`;
      const rows = it.table.rows.map((r) => `| ${r.join(' | ')} |`);
      return `\n${cap}\n\n${[head, rule, ...rows].join('\n')}\n`;
    }
    return `\n[${cap}]\n`;
  });
  return resolveRefs(lines.join('\n'), numbers, mode).replace(/\n{3,}/g, '\n\n').trim();
}
