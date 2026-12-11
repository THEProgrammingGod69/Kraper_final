'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useState } from 'react';
import { ArrowRight, Download, FileCode2, FileText, FileType2, Printer, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react';
import { Bar, ScoreRing } from '@/components/ui/Score';
import Button from '@/components/ui/Button';
import { VERDICT_LABEL, isCopy } from '@/lib/sections';
import { FORMATS, type Change, type FormattingMode, type PaperDetail, type Report } from '@/lib/types';

export type Tab = 'originality' | 'rewrites' | 'sources' | 'export';

const TABS: { id: Tab; label: string }[] = [
  { id: 'originality', label: 'Originality' },
  { id: 'rewrites', label: 'Rewrites' },
  { id: 'sources', label: 'Sources' },
  { id: 'export', label: 'Export' },
];

export default function Inspector({ paper, mode, tab, setTab, busy, onDeplag, onCheck, onJump, onExport }: {
  paper: PaperDetail; mode: FormattingMode; tab: Tab; setTab: (t: Tab) => void; busy: null | 'deplag' | 'check';
  onDeplag: () => void; onCheck: () => void; onJump: (key: string) => void;
  onExport: (kind: 'tex' | 'docx' | 'md' | 'pdf') => Promise<void> | void;
}) {
  const dep = paper.metadata.deplagiarization;
  const count = dep?.changes.filter((c) => c.status === 'rewritten').length ?? 0;
  return (
    <div className="flex h-full flex-col">
      <div className="flex gap-1 border-b hairline px-3 pt-3">
        {TABS.map((t) => (
          <button key={t.id} onClick={() => setTab(t.id)} className={`focus-ring relative rounded-t-lg px-3 pb-2.5 pt-1.5 text-[12.5px] transition-colors ${tab === t.id ? 'text-white' : 'text-lavender/50 hover:text-lavender-soft'}`}>
            {t.label}{t.id === 'rewrites' && count > 0 && <span className="ml-1.5 rounded bg-orig/15 px-1 font-mono text-[10px] text-orig">{count}</span>}
            {tab === t.id && <motion.span layoutId="insp-tab" className="absolute inset-x-2 -bottom-px h-px bg-lavender" />}
          </button>
        ))}
      </div>
      <div className="flex-1 overflow-y-auto overflow-x-hidden p-5">
        <AnimatePresence mode="wait" initial={false}>
          <motion.div key={tab} initial={{ opacity: 0, x: 10 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -10 }}
            transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}>
            {tab === 'originality' && <OriginalityPanel paper={paper} busy={busy} onDeplag={onDeplag} onCheck={onCheck} onJump={onJump} />}
            {tab === 'rewrites' && <RewritesPanel changes={dep?.changes ?? []} onJump={onJump} model={dep?.model.model} />}
            {tab === 'sources' && <SourcesPanel paper={paper} />}
            {tab === 'export' && <ExportPanel onExport={onExport} mode={mode} />}
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}

function OriginalityPanel({ paper, busy, onDeplag, onCheck, onJump }: { paper: PaperDetail; busy: null | 'deplag' | 'check'; onDeplag: () => void; onCheck: () => void; onJump: (k: string) => void }) {
  const r: Report | null = paper.report;
  const o = paper.metadata.originality;
  if (!r) {
    return (
      <div className="py-10 text-center">
        <ShieldCheck className="mx-auto h-8 w-8 text-lavender/40" />
        <p className="mt-4 text-[14px] text-white">No originality check yet</p>
        <p className="mt-1 text-[12.5px] text-lavender/50">Run Model II to detect and rewrite anything too close to its sources.</p>
        <div className="mt-6 flex flex-col gap-2">
          <Button onClick={onDeplag} loading={busy === 'deplag'} disabled={!!busy}><Sparkles className="h-4 w-4" />Run Model II</Button>
          <Button variant="ghost" onClick={onCheck} loading={busy === 'check'} disabled={!!busy}>Check only</Button>
        </div>
      </div>
    );
  }
  const s = r.summary;
  const flagged = (s.verdicts.uncited_copy ?? 0) + (s.verdicts.needs_quotes ?? 0) + (s.verdicts.uncited_paraphrase ?? 0);
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-5">
        <ScoreRing value={s.similarity} size={118} label="similarity" />
        <div className="space-y-2.5">
          <div>
            <p className="font-mono text-[10px] uppercase text-lavender/40">flagged now</p>
            <p className="font-display text-[26px] leading-none text-white">{s.flagged}%</p>
          </div>
          {o && o.rewritten > 0 && (
            <p className="flex items-center gap-1.5 font-mono text-[11px] text-lavender/55">
              <span className="text-copy">{o.flagged_before}%</span><ArrowRight className="h-3 w-3" /><span className="text-orig">{o.flagged}%</span>
              <span className="text-lavender/35">after Model II</span>
            </p>
          )}
          <p className="text-[11.5px] text-lavender/40">{s.words.toLocaleString()} words · {s.sections_checked} sections</p>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-2">
        {[
          ['Copied', (s.verdicts.uncited_copy ?? 0) + (s.verdicts.needs_quotes ?? 0), 'text-copy'],
          ['Paraphrased', s.verdicts.uncited_paraphrase ?? 0, 'text-para'],
          ['Cited / quoted', (s.verdicts.cited_paraphrase ?? 0) + (s.verdicts.quoted ?? 0), 'text-lavender'],
        ].map(([l, n, c]) => (
          <div key={l as string} className="rounded-xl border hairline px-3 py-2.5">
            <p className={`font-display text-xl ${c}`}>{n as number}</p>
            <p className="text-[11px] text-lavender/45">{l}</p>
          </div>
        ))}
      </div>

      <div className="flex gap-2">
        <Button className="flex-1" onClick={onDeplag} loading={busy === 'deplag'} disabled={!!busy || flagged === 0} title={flagged === 0 ? 'Nothing flagged' : undefined}><Sparkles className="h-4 w-4" />{flagged ? `Rewrite ${flagged} flagged` : 'Nothing to rewrite'}</Button>
        <Button variant="outline" onClick={onCheck} loading={busy === 'check'} disabled={!!busy} title="Re-check without rewriting"><RefreshCw className="h-4 w-4" /></Button>
      </div>

      <div>
        <p className="label-mono mb-3">By section</p>
        <div className="space-y-2.5">
          {r.sections.map((sec) => (
            <button key={sec.section_key} onClick={() => onJump(sec.section_key)} className="grid w-full grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1.5 rounded-lg px-1 py-1 text-left hover:bg-white/[0.02]">
              <span className="truncate text-[12.5px] text-lavender-soft/80">{sec.heading}</span>
              <span className="font-mono text-[11px] text-lavender/45">{sec.similarity.toFixed(1)}%</span>
              <span className="col-span-2"><Bar value={sec.similarity} /></span>
            </button>
          ))}
        </div>
      </div>

      <p className="border-t hairline pt-4 font-mono text-[10.5px] leading-relaxed text-lavender/35">
        {r.checker_version} · checked {new Date(r.checked_at).toLocaleString()} · {(r.duration_ms / 1000).toFixed(1)}s
        {r.notes.map((n) => <span key={n} className="mt-1 block text-para/70">{n}</span>)}
      </p>
    </div>
  );
}

function RewritesPanel({ changes, onJump, model }: { changes: Change[]; onJump: (k: string) => void; model?: string }) {
  const [filter, setFilter] = useState<'all' | 'rewritten' | 'unresolved'>('all');
  if (!changes.length) {
    return <p className="py-10 text-center text-[13px] text-lavender/50">Model II has not rewritten anything in this paper yet.</p>;
  }
  // Latest attempt per original sentence.
  const latest = [...new Map(changes.map((c) => [`${c.section_key}|${c.original}`, c])).values()];
  const shown = latest.filter((c) => filter === 'all' || (filter === 'rewritten' ? c.status === 'rewritten' : c.status !== 'rewritten'));
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex gap-1 rounded-lg border hairline p-0.5">
          {(['all', 'rewritten', 'unresolved'] as const).map((f) => (
            <button key={f} onClick={() => setFilter(f)} className={`rounded-md px-2.5 py-1 text-[11.5px] capitalize ${filter === f ? 'bg-white/[0.07] text-white' : 'text-lavender/50 hover:text-white'}`}>{f}</button>
          ))}
        </div>
        {model && <span className="truncate pl-2 font-mono text-[10.5px] text-lavender/35">{model}</span>}
      </div>
      {shown.map((c, i) => (
        <motion.div key={i} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.03, 0.3) }} className="rounded-xl border hairline bg-ink-950/30 p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <button onClick={() => onJump(c.section_key)} className="truncate text-[12px] font-medium text-lavender-soft hover:text-white">{c.heading}</button>
            <span className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${c.status === 'rewritten' ? 'bg-orig/12 text-orig' : 'bg-para/12 text-para'}`}>{c.status === 'rewritten' ? 'rewritten' : 'needs you'}</span>
          </div>
          <p className={`text-[12.5px] leading-relaxed ${c.status === 'rewritten' ? 'text-lavender/45 line-through decoration-copy/50' : 'text-lavender-soft/80'}`}>{c.original}</p>
          {c.rewritten && <p className="mt-2 border-l-2 border-orig/50 pl-3 text-[12.5px] leading-relaxed text-white">{c.rewritten}</p>}
          <div className="mt-3 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[10.5px] text-lavender/45">
            <span className={isCopy(c.verdict) ? 'text-copy/80' : 'text-para/80'}>{VERDICT_LABEL[c.verdict]}</span>
            {c.before.similarity != null && c.after.source_similarity != null && <span>source {c.before.similarity.toFixed(2)} → {c.after.source_similarity.toFixed(2)}</span>}
            {c.after.meaning != null && <span>meaning {c.after.meaning.toFixed(2)}</span>}
            {c.after.shared_run != null && c.status === 'rewritten' && <span>max shared run {c.after.shared_run}w</span>}
          </div>
          {c.status !== 'rewritten' && c.reason && <p className="mt-2 text-[11.5px] text-para/80">{c.reason}</p>}
          <p className="mt-2 truncate text-[11px] italic text-lavender/35" title={c.source_title}>vs. {c.source_title}</p>
        </motion.div>
      ))}
    </div>
  );
}

function SourcesPanel({ paper }: { paper: PaperDetail }) {
  const refs = paper.references;
  const matched = paper.report?.sources ?? [];
  return (
    <div className="space-y-7">
      <div>
        <p className="label-mono mb-3">Reference list · {refs.length}</p>
        {refs.length === 0 && <p className="text-[12.5px] text-lavender/45">No sources were cited.</p>}
        <ol className="space-y-3">
          {refs.map((r) => (
            <li key={r.position} className="text-[12.5px] leading-relaxed text-lavender-soft/80">
              <span className="font-mono text-lavender">[{r.position}]</span> {r.raw_citation}
              <span className="mt-1 flex gap-3 font-mono text-[10.5px]">
                {r.is_verified ? <span className="text-orig/80">verified</span> : <span className="text-para/80">unverified</span>}
                {r.doi && <a className="text-lavender/50 hover:text-white" href={`https://doi.org/${r.doi}`} target="_blank" rel="noreferrer">doi</a>}
                {!r.doi && r.url && <a className="text-lavender/50 hover:text-white" href={r.url} target="_blank" rel="noreferrer">link</a>}
              </span>
            </li>
          ))}
        </ol>
      </div>
      <div>
        <p className="label-mono mb-3">Closest corpus matches</p>
        {matched.length === 0 && <p className="text-[12.5px] text-lavender/45">Nothing in the corpus overlaps with the current text.</p>}
        <ul className="space-y-2.5">
          {matched.slice(0, 12).map((s) => (
            <li key={s.id} className="rounded-lg border hairline px-3 py-2.5">
              <p className="text-[12.5px] text-white">{s.title}</p>
              <p className="mt-1 font-mono text-[10.5px] text-lavender/45">{s.words} words · {s.matches} match{s.matches === 1 ? '' : 'es'}{s.pages.length ? ` · p. ${s.pages.join(', ')}` : ''}</p>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function ExportPanel({ onExport, mode }: { onExport: (k: 'tex' | 'docx' | 'md' | 'pdf') => Promise<void> | void; mode: FormattingMode }) {
  const fmt = FORMATS.find((f) => f.id === mode)!;
  const [busy, setBusy] = useState<string | null>(null);
  const run = async (k: 'tex' | 'docx' | 'md' | 'pdf') => { setBusy(k); try { await onExport(k); } finally { setBusy(null); } };
  const items = [
    { k: 'pdf' as const, icon: Printer, title: `${fmt.label} PDF`, sub: `Print-ready · ${fmt.sub}` },
    { k: 'tex' as const, icon: FileCode2, title: `${fmt.label} LaTeX`, sub: mode === 'IEEE' ? 'IEEEtran, figures as TikZ' : 'llncs + splncs04, figures as TikZ' },
    { k: 'docx' as const, icon: FileType2, title: 'Word document', sub: '.docx, Times New Roman, tables included' },
    { k: 'md' as const, icon: FileText, title: 'Markdown', sub: 'Plain text with headings and tables' },
  ];
  return (
    <div className="space-y-2">
      <p className="pb-1 text-[11.5px] text-lavender/45">Format: <span className="text-lavender-soft">{fmt.label}</span>. Switch it from the toolbar.</p>
      {items.map(({ k, icon: Icon, title, sub }) => (
        <button key={k} onClick={() => run(k)} disabled={!!busy} className="focus-ring group flex w-full items-center gap-4 rounded-xl border hairline px-4 py-3.5 text-left transition-colors hover:border-[var(--line-strong)] hover:bg-white/[0.02] disabled:opacity-60">
          <span className="grid h-9 w-9 place-items-center rounded-lg bg-lavender/[0.07] text-lavender"><Icon className="h-4 w-4" /></span>
          <span className="flex-1"><span className="block text-[13.5px] text-white">{title}</span><span className="block text-[11.5px] text-lavender/45">{sub}</span></span>
          <Download className={`h-4 w-4 text-lavender/40 transition-transform group-hover:translate-y-0.5 ${busy === k ? 'animate-bounce' : ''}`} />
        </button>
      ))}
    </div>
  );
}
