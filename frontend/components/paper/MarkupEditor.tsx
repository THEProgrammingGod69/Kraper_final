'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useDeferredValue, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import {
  AtSign, Bold, Check, Code2, Columns2, Eye, Hash, Heading, Italic, List, ListOrdered, PenLine, Sigma, SquareFunction, X,
} from 'lucide-react';
import { floatLabel } from '@/lib/figures';
import { renderSection, type FloatCtx } from '@/lib/render';
import type { Reference } from '@/lib/types';

type Pane = 'write' | 'split' | 'preview';
const PANE_KEY = 'kraper.markup-pane';

/**
 * The section editor of the Review view: the section's text in the app's
 * light markup, with a toolbar for it (bold, italic, math, equations, lists,
 * subheadings, citations, figure and table references), keyboard shortcuts,
 * and a live preview drawn by the same renderer as the page.
 */
export default function MarkupEditor({ value, onChange, onSave, onCancel, saving, err, sectionKey, ctx, references }: {
  value: string; onChange: (v: string) => void; onSave: () => void; onCancel: () => void; saving: boolean; err: string | null;
  sectionKey: string; ctx: FloatCtx; references: Reference[];
}) {
  const ta = useRef<HTMLTextAreaElement>(null);
  const [pane, setPane] = useState<Pane>(() => (typeof window !== 'undefined' && (localStorage.getItem(PANE_KEY) as Pane)) || 'write');
  const [picker, setPicker] = useState<null | 'cite' | 'ref'>(null);
  const [filter, setFilter] = useState('');
  const preview = useDeferredValue(value);

  useEffect(() => { localStorage.setItem(PANE_KEY, pane); }, [pane]);

  /** Replace the selection with before + selection + after, keeping the selection on the wrapped text. */
  const edit = (before: string, after = '', placeholder = '') => {
    const el = ta.current;
    if (!el) return;
    const { selectionStart: s, selectionEnd: e } = el;
    const sel = value.slice(s, e) || placeholder;
    const next = value.slice(0, s) + before + sel + after + value.slice(e);
    onChange(next);
    requestAnimationFrame(() => { el.focus(); el.setSelectionRange(s + before.length, s + before.length + sel.length); });
  };

  /** Insert a block (equation, heading) on its own paragraph. */
  const block = (text: string, caretAt = -1) => {
    const el = ta.current;
    if (!el) return;
    const { selectionStart: s, selectionEnd: e } = el;
    const pre = value.slice(0, s), post = value.slice(e);
    const lead = !pre || pre.endsWith('\n\n') ? '' : pre.endsWith('\n') ? '\n' : '\n\n';
    const tail = !post || post.startsWith('\n\n') ? '' : post.startsWith('\n') ? '\n' : '\n\n';
    const next = pre + lead + text + tail + post;
    onChange(next);
    const at = s + lead.length + (caretAt >= 0 ? caretAt : text.length);
    requestAnimationFrame(() => { el.focus(); el.setSelectionRange(at, at); });
  };

  /** Prefix every selected line (lists, headings). */
  const lines = (prefix: (i: number) => string) => {
    const el = ta.current;
    if (!el) return;
    const s = value.lastIndexOf('\n', el.selectionStart - 1) + 1;
    let e = value.indexOf('\n', el.selectionEnd);
    if (e < 0) e = value.length;
    const chunk = value.slice(s, e).split('\n').map((l, i) => prefix(i) + l.replace(/^\s*(?:[-*•]|\d+[.)]|#{1,4})\s+/, '')).join('\n');
    onChange(value.slice(0, s) + chunk + value.slice(e));
    requestAnimationFrame(() => { el.focus(); el.setSelectionRange(s, s + chunk.length); });
  };

  const insert = (text: string) => {
    const el = ta.current;
    if (!el) return;
    const s = el.selectionStart;
    const pad = s > 0 && !/\s/.test(value[s - 1]) && !text.startsWith(' ') ? ' ' : '';
    edit(pad + text);
    setPicker(null); setFilter('');
  };

  /** Formatting shortcuts, in the text area. */
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === 'b') { e.preventDefault(); edit('**', '**', 'bold text'); }
    else if (mod && e.key.toLowerCase() === 'i') { e.preventDefault(); edit('*', '*', 'italic text'); }
    else if (mod && e.key.toLowerCase() === 'e') { e.preventDefault(); edit('$', '$', 'x'); }
  };

  /** Save and cancel work anywhere in the editor (toolbar, picker, preview), not only in the text area. */
  const onEditorKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const mod = e.ctrlKey || e.metaKey;
    if (mod && (e.key.toLowerCase() === 's' || e.key === 'Enter')) { e.preventDefault(); onSave(); }
    else if (e.key === 'Escape') { e.preventDefault(); if (picker) { setPicker(null); ta.current?.focus(); } else onCancel(); }
  };

  const tools = [
    { icon: Bold, label: 'Bold (Ctrl+B)', run: () => edit('**', '**', 'bold text') },
    { icon: Italic, label: 'Italic (Ctrl+I)', run: () => edit('*', '*', 'italic text') },
    { icon: Code2, label: 'Monospace', run: () => edit('`', '`', 'code') },
    { icon: Sigma, label: 'Inline math (Ctrl+E)', run: () => edit('$', '$', 'x'), sep: true },
    { icon: SquareFunction, label: 'Display equation', run: () => block('$$  $$', 3) },
    { icon: Heading, label: 'Subheading', run: () => block('### Subheading', 4), sep: true },
    { icon: List, label: 'Bullet list', run: () => lines(() => '- ') },
    { icon: ListOrdered, label: 'Numbered list', run: () => lines((i) => `${i + 1}. `) },
  ];

  const floats = useMemo(() => [...ctx.items.values()].map((it) => {
    const n = ctx.numbers[it.id];
    return { id: it.id, label: n ? floatLabel(n.kind, n.number, ctx.mode, true, true) : it.id, caption: it.caption ?? '' };
  }), [ctx]);
  const refs = useMemo(() => references.map((r) => ({ n: r.position, text: (r.raw_citation ?? '').replace(/^\s*\[\d+\]\s*/, '') })), [references]);
  const q = filter.trim().toLowerCase();
  const words = value.trim().split(/\s+/).filter(Boolean).length;

  const toolbar = (
    <div className="flex flex-wrap items-center gap-0.5 rounded-t-lg border border-b-0 border-[#8176AF]/30 bg-[#efecf7] px-1.5 py-1 font-sans">
      {tools.map((t) => (
        <span key={t.label} className="flex items-center">
          {t.sep && <span className="mx-1 h-4 w-px bg-[#8176AF]/25" />}
          <motion.button type="button" whileTap={{ scale: 0.88 }} onClick={t.run} title={t.label} aria-label={t.label}
            className="grid h-7 w-7 place-items-center rounded-md text-[#4a4360] transition-colors hover:bg-[#8176AF]/15 hover:text-[#1d1a27]">
            <t.icon className="h-3.5 w-3.5" />
          </motion.button>
        </span>
      ))}
      <span className="mx-1 h-4 w-px bg-[#8176AF]/25" />
      {([['cite', AtSign, 'Cite a reference', refs.length], ['ref', Hash, 'Refer to a figure or table', floats.length]] as const).map(([k, Icon, label, count]) => (
        <motion.button key={k} type="button" whileTap={{ scale: 0.92 }} disabled={!count}
          onClick={() => { setPicker(picker === k ? null : k); setFilter(''); }} title={count ? label : `${label} (none in this paper)`}
          className={`flex h-7 items-center gap-1 rounded-md px-2 text-[12px] transition-colors disabled:opacity-35 ${picker === k ? 'bg-[#302C42] text-white' : 'text-[#4a4360] hover:bg-[#8176AF]/15 hover:text-[#1d1a27]'}`}>
          <Icon className="h-3.5 w-3.5" />{k === 'cite' ? 'Cite' : 'Fig/Table'}
        </motion.button>
      ))}
      <div className="relative ml-auto flex items-center gap-0.5 rounded-md bg-white/70 p-0.5">
        {([['write', PenLine, 'Write'], ['split', Columns2, 'Write + preview'], ['preview', Eye, 'Preview']] as const).map(([k, Icon, label]) => (
          <button key={k} type="button" onClick={() => setPane(k)} title={label} aria-label={label}
            className={`relative grid h-6 w-7 place-items-center rounded ${pane === k ? 'text-white' : 'text-[#6a6380] hover:text-[#1d1a27]'}`}>
            {pane === k && <motion.span layoutId={`pane-pill-${sectionKey}`} className="absolute inset-0 rounded bg-[#302C42]" transition={{ type: 'spring', stiffness: 520, damping: 38 }} />}
            <Icon className="relative h-3.5 w-3.5" />
          </button>
        ))}
      </div>
    </div>
  );

  return (
    <div className="font-sans" onKeyDown={onEditorKey}>
      {toolbar}
      <div className="relative">
        <AnimatePresence>
          {picker && (
            <motion.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.16 }}
              className="absolute left-2 right-2 top-1 z-20 max-h-72 overflow-hidden rounded-xl border border-[#8176AF]/30 bg-white shadow-2xl">
              <div className="flex items-center gap-2 border-b border-[#8176AF]/15 px-3 py-2">
                <input autoFocus value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={picker === 'cite' ? 'Search references…' : 'Search figures and tables…'}
                  className="flex-1 bg-transparent text-[13px] text-[#1d1a27] outline-none placeholder:text-[#9a93b0]" />
                <button type="button" onClick={() => setPicker(null)} className="text-[#6a6380] hover:text-[#1d1a27]"><X className="h-3.5 w-3.5" /></button>
              </div>
              <ul className="max-h-60 overflow-y-auto py-1">
                {picker === 'cite'
                  ? refs.filter((r) => !q || r.text.toLowerCase().includes(q) || String(r.n) === q).map((r, i) => (
                    <motion.li key={r.n} initial={{ opacity: 0, x: -4 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: Math.min(i, 12) * 0.015 }}>
                      <button type="button" onClick={() => insert(`[${r.n}]`)} className="flex w-full gap-2.5 px-3 py-1.5 text-left text-[12.5px] text-[#2c2740] hover:bg-[#8176AF]/10">
                        <span className="w-7 shrink-0 font-mono text-[#5f5490]">[{r.n}]</span><span className="line-clamp-2">{r.text}</span>
                      </button>
                    </motion.li>
                  ))
                  : floats.filter((f) => !q || `${f.label} ${f.caption}`.toLowerCase().includes(q)).map((f, i) => (
                    <motion.li key={f.id} initial={{ opacity: 0, x: -4 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: Math.min(i, 12) * 0.015 }}>
                      <button type="button" onClick={() => insert(`[[ref:${f.id}]]`)} className="flex w-full gap-2.5 px-3 py-1.5 text-left text-[12.5px] text-[#2c2740] hover:bg-[#8176AF]/10">
                        <span className="w-16 shrink-0 font-medium text-[#5f5490]">{f.label}</span><span className="line-clamp-2">{f.caption}</span>
                      </button>
                    </motion.li>
                  ))}
              </ul>
            </motion.div>
          )}
        </AnimatePresence>
        <div className={`grid ${pane === 'split' ? 'md:grid-cols-2' : ''}`}>
          {pane !== 'preview' && (
            <textarea
              ref={ta} value={value} onChange={(e) => onChange(e.target.value)} onKeyDown={onKey} autoFocus spellCheck
              aria-label="Section text"
              className={`min-h-[240px] w-full resize-y border border-[#8176AF]/40 bg-white p-4 font-read text-[15px] leading-relaxed text-[#1d1a27] outline-none transition-shadow focus:border-[#8176AF] focus:ring-4 focus:ring-[#8176AF]/15 ${pane === 'split' ? 'rounded-bl-lg md:rounded-bl-lg md:rounded-br-none' : 'rounded-b-lg'}`}
              style={{ height: Math.min(720, Math.max(240, value.split('\n').length * 26 + value.length / (pane === 'split' ? 1.8 : 3))) }}
            />
          )}
          {pane !== 'write' && (
            <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.25 }}
              className={`max-h-[720px] min-h-[240px] overflow-y-auto border border-[#8176AF]/30 bg-[#fbfaff] p-4 font-read text-[15px] ${pane === 'split' ? 'rounded-br-lg border-t-0 md:border-l-0 md:border-t' : 'rounded-b-lg'}`}>
              <p className="mb-2 font-sans text-[10px] uppercase tracking-[0.14em] text-[#9a93b0]">preview</p>
              {preview.trim() ? renderSection(preview, [], sectionKey, ctx) : <p className="font-sans text-[13px] italic text-[#9a93b0]">Nothing to preview yet.</p>}
            </motion.div>
          )}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-[12px] text-[#6a6380]">{words} words · Ctrl+B bold · Ctrl+I italic · Ctrl+E math · Ctrl+S save · Esc cancel</span>
        <span className="flex gap-2">
          {err && <span className="self-center text-[12px] text-[#c2474a]">{err}</span>}
          <button type="button" onClick={onCancel} className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] text-[#4a4360] hover:bg-black/5"><X className="h-3.5 w-3.5" />Cancel</button>
          <motion.button type="button" whileTap={{ scale: 0.96 }} onClick={onSave} disabled={saving}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#302C42] px-3 text-[13px] text-white hover:bg-[#211E2E] disabled:opacity-60">
            <Check className="h-3.5 w-3.5" />{saving ? 'Saving…' : 'Save'}
          </motion.button>
        </span>
      </div>
    </div>
  );
}
