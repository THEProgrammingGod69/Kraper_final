'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Check, PencilLine, X } from 'lucide-react';
import { numberFloats } from '@/lib/figures';
import { renderSection, type FloatCtx, type Mark } from '@/lib/render';
import { SECTIONS, romanFor, VERDICT_LABEL, isCopy, isFlagged } from '@/lib/sections';
import type { FormattingMode, PaperDetail, Section } from '@/lib/types';

export const modeOf = (paper: PaperDetail): FormattingMode => (paper.paper.formatting_mode === 'SPRINGER' ? 'SPRINGER' : 'IEEE');

/** Figures/tables context for the renderer: items by id and their numbers in reading order. */
export function floatCtx(paper: PaperDetail, mode: FormattingMode): FloatCtx {
  const items = paper.figures ?? [];
  const sections = paper.sections.filter((s) => s.section_key !== 'references').map((s) => [s.section_key, s.content] as [string, string | null]);
  return { items: new Map(items.map((it) => [it.id, it])), numbers: numberFloats(sections, items), mode };
}

/** "IV" in IEEE, "4" in Springer LNCS. */
export function sectionNumber(key: string, mode: FormattingMode) {
  const r = romanFor(key);
  if (!r || mode === 'IEEE') return r;
  return String(SECTIONS.filter((x) => x.roman).findIndex((x) => x.key === key) + 1);
}

export type Layers = { flagged: boolean; rewrites: boolean };

/** Highlight ranges for one section: detector matches (if the report checked this exact text) and Model II rewrites. */
export function marksFor(paper: PaperDetail, s: Section, layers: Layers): Mark[] {
  const content = s.content ?? '';
  const marks: Mark[] = [];
  if (layers.rewrites) {
    const changes = paper.metadata.deplagiarization?.changes ?? [];
    changes.forEach((c, i) => {
      if (c.section_key !== s.section_key || c.status !== 'rewritten' || !c.rewritten) return;
      const at = content.indexOf(c.rewritten);
      if (at < 0) return;
      marks.push({
        start: at, end: at + c.rewritten.length, kind: 'rewrite', id: `rw-${i}`,
        title: `Rewritten by Model II\nwas: ${c.original}`,
      });
    });
  }
  if (layers.flagged && paper.report) {
    const rs = paper.report.sections.find((x) => x.section_key === s.section_key);
    if (rs && rs.content === content) {
      for (const m of rs.matches) {
        if (!isFlagged(m.verdict)) continue;
        if (marks.some((k) => k.start < m.end && k.end > m.start)) continue;
        marks.push({
          start: m.start, end: m.end, kind: isCopy(m.verdict) ? 'copy' : 'para',
          title: `${VERDICT_LABEL[m.verdict]}${m.similarity != null ? ` · ${(m.similarity * 100).toFixed(0)}% similar` : ''}\nsource: ${m.source_text.slice(0, 220)}${m.source_text.length > 220 ? '…' : ''}`,
        });
      }
    }
  }
  return marks.sort((a, b) => a.start - b.start);
}

function SectionBlock({ paper, s, layers, onSave, ctx }: {
  paper: PaperDetail; s: Section; layers: Layers; onSave: (key: string, content: string) => Promise<void>; ctx: FloatCtx;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(s.content ?? '');
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const marks = useMemo(() => marksFor(paper, s, layers), [paper, s, layers]);
  const roman = sectionNumber(s.section_key, ctx.mode);
  const ieee = ctx.mode === 'IEEE';
  const isAbstract = s.section_key === 'abstract';
  const isKeywords = s.section_key === 'keywords';

  const save = async () => {
    setSaving(true); setErr(null);
    try { await onSave(s.section_key, text); setEditing(false); }
    catch (e) { setErr((e as Error).message); }
    finally { setSaving(false); }
  };

  const heading = isAbstract || isKeywords ? null : (
    ieee ? (
      <h3 className="mb-3 mt-8 text-center font-read text-[13.5px] font-semibold uppercase tracking-[0.14em] text-[#2c2740]">
        {roman && <span className="mr-2">{roman}.</span>}{s.heading}
      </h3>
    ) : (
      <h3 className="mb-3 mt-8 font-read text-[17px] font-bold text-[#2c2740]">
        {roman && <span className="mr-3">{roman}</span>}{s.heading}
      </h3>
    )
  );

  return (
    // IEEE: a section being edited spans both columns, so the editor is not a narrow strip.
    <section id={`sec-${s.section_key}`} className={`group/sec relative scroll-mt-28 ${ieee && editing ? 'ieee-span' : ''}`}>
      {heading}
      <div className={`pointer-events-none absolute top-0 z-10 opacity-0 ${ieee ? 'right-0' : '-right-3 translate-x-full'} transition-opacity group-hover/sec:pointer-events-auto group-hover/sec:opacity-100 print:hidden`}>
        {!editing && (
          <button onClick={() => { setText(s.content ?? ''); setEditing(true); }} className="grid h-8 w-8 place-items-center rounded-lg bg-ink-800 text-lavender shadow-lg ring-1 ring-white/10 hover:text-white" title={`Edit ${s.heading}`}>
            <PencilLine className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      <AnimatePresence mode="wait" initial={false}>
        {editing ? (
          <motion.div key="edit" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="print:hidden">
            <textarea
              value={text} onChange={(e) => setText(e.target.value)} autoFocus spellCheck
              className="min-h-[220px] w-full resize-y rounded-lg border border-[#8176AF]/40 bg-white p-4 font-read text-[15px] leading-relaxed text-[#1d1a27] outline-none focus:border-[#8176AF] focus:ring-4 focus:ring-[#8176AF]/15"
              style={{ height: Math.min(720, Math.max(220, text.split('\n').length * 26 + text.length / 3)) }}
            />
            <div className="mt-2 flex items-center justify-between font-sans">
              <span className="text-[12px] text-[#6a6380]">{text.trim().split(/\s+/).filter(Boolean).length} words · **bold**, $math$, [n] citations, - lists, [[ref:fig1]] figure refs</span>
              <span className="flex gap-2">
                {err && <span className="self-center text-[12px] text-[#c2474a]">{err}</span>}
                <button onClick={() => setEditing(false)} className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] text-[#4a4360] hover:bg-black/5"><X className="h-3.5 w-3.5" />Cancel</button>
                <button onClick={save} disabled={saving} className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#302C42] px-3 text-[13px] text-white hover:bg-[#211E2E] disabled:opacity-60"><Check className="h-3.5 w-3.5" />{saving ? 'Saving…' : 'Save'}</button>
              </span>
            </div>
          </motion.div>
        ) : isAbstract ? (
          ieee ? (
            <motion.div key="view" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="text-[13px] font-semibold leading-[1.45] [&_p]:text-justify">
              <div className="[&>p:first-child]:before:mr-1 [&>p:first-child]:before:italic [&>p:first-child]:before:content-['Abstract—']">
                {renderSection(s.content ?? '', marks, s.section_key, ctx)}
              </div>
            </motion.div>
          ) : (
            <motion.div key="view" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="mx-auto max-w-[88%] text-[14.5px] [&_p]:text-justify">
              <div className="[&>p:first-child]:before:mr-1.5 [&>p:first-child]:before:font-bold [&>p:first-child]:before:content-['Abstract.']">
                {renderSection(s.content ?? '', marks, s.section_key, ctx)}
              </div>
            </motion.div>
          )
        ) : isKeywords ? (
          <motion.p key="view" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className={ieee ? 'mt-1 mb-3 text-[13px] font-semibold leading-[1.45]' : 'mx-auto mt-3 max-w-[88%] text-[14.5px]'}>
            {ieee ? <em className="mr-1">Index Terms—</em> : <strong className="mr-1.5">Keywords:</strong>}
            {(() => {
              const kw = (s.content ?? '').replace(/^\s*(keywords|index terms)\s*[:—-]\s*/i, '').trim();
              return ieee ? kw : kw.split(/\s*[,;]\s*/).filter(Boolean).join(' · ');
            })()}
          </motion.p>
        ) : (
          <motion.div key="view" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
            {s.content?.trim()
              ? renderSection(s.content, marks, s.section_key, ctx)
              : <p className="text-center font-sans text-[13px] italic text-[#8a83a0]">This section was not generated.</p>}
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}

export default function PaperSheet({ paper, layers, onSave }: {
  paper: PaperDetail; layers: Layers; onSave: (key: string, content: string) => Promise<void>;
}) {
  const body = paper.sections.filter((s) => s.section_key !== 'references');
  const mode = modeOf(paper);
  const ieee = mode === 'IEEE';
  const ctx = useMemo(() => floatCtx(paper, mode), [paper, mode]);
  // IEEE sets the body in two columns, as the typeset PDF does. Each section is a band of two
  // balanced columns (the abstract and index terms open the first band), so the page reads
  // section by section instead of down one long column and back up the other.
  const bands: Section[][] = [];
  let open: Section[] = [];
  for (const s of body) {
    open.push(s);
    if (s.section_key !== 'abstract' && s.section_key !== 'keywords') { bands.push(open); open = []; }
  }
  if (open.length) bands.push(open);
  const block = (s: Section) => <SectionBlock key={s.section_key} paper={paper} s={s} layers={layers} onSave={onSave} ctx={ctx} />;

  // A display equation that cannot wrap (an aligned block, a wide fraction) is scaled down to its
  // column, as the PDF scales it to the column width, rather than scrolled sideways.
  const root = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const fit = () => root.current?.querySelectorAll<HTMLElement>('.math-display').forEach((el) => {
      el.style.fontSize = '';
      if (el.scrollWidth > el.clientWidth + 1) el.style.fontSize = `${Math.max(0.6, el.clientWidth / el.scrollWidth)}em`;
    });
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  });

  return (
    <article ref={root} id="print-root" className={`paper-prose ${ieee ? 'paper-ieee' : ''} relative mx-auto w-full max-w-[820px] rounded-[6px] bg-paper px-[clamp(24px,7%,80px)] pb-20 pt-16 shadow-[0_40px_120px_-40px_rgba(0,0,0,0.75),0_0_0_1px_rgba(255,255,255,0.06)]`}>
      <header className="mb-10 text-center">
        <h1 className="font-read text-[clamp(26px,3.2vw,34px)] font-medium leading-[1.15] text-[#15121f]">{paper.paper.title}</h1>
        {paper.authors.length > 0 && (
          <div className="mt-6 flex flex-wrap justify-center gap-x-10 gap-y-4">
            {paper.authors.map((a) => (
              <div key={a.position} className="text-center text-[13.5px] leading-snug">
                <p className="font-medium text-[#1d1a27]">{a.name}</p>
                {a.department && <p className="italic text-[#4a4360]">{a.department}</p>}
                {a.institution && <p className="italic text-[#4a4360]">{a.institution}</p>}
                {a.email && <p className="font-mono text-[11.5px] text-[#5f5490]">{a.email}</p>}
              </div>
            ))}
          </div>
        )}
      </header>

      {ieee
        ? bands.map((band) => <div key={band[0].section_key} className="ieee-cols">{band.map(block)}</div>)
        : body.map(block)}

      {paper.references.length > 0 && (
        <section id="sec-references" className={`scroll-mt-28 ${ieee ? 'ieee-cols' : ''}`}>
          <h3 className="mb-3 mt-10 text-center font-read text-[13.5px] font-semibold uppercase tracking-[0.14em] text-[#2c2740]">References</h3>
          <ol className={`!ml-0 !list-none space-y-1.5 leading-snug ${ieee ? 'text-[12px]' : 'text-[13.5px]'}`}>
            {paper.references.map((r) => (
              <li key={r.position} className="grid grid-cols-[2.2em_1fr]"><span className="text-[#5f5490]">[{r.position}]</span><span>{r.raw_citation}</span></li>
            ))}
          </ol>
        </section>
      )}
    </article>
  );
}
