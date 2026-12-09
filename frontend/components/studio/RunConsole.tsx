'use client';

import { AnimatePresence, motion, useSpring, useTransform } from 'framer-motion';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight, BookOpenCheck, Check, Circle, FileText, Library, Loader2, RotateCcw, ScanSearch, Sparkles, Table2, Wand2, Workflow, X,
} from 'lucide-react';
import { SECTIONS } from '@/lib/sections';
import Button from '@/components/ui/Button';
import type { Change, ModelRef, Originality } from '@/lib/types';

export type SectionState = 'queued' | 'writing' | 'generated' | 'failed';
export type StepState = 'pending' | 'running' | 'done' | 'skipped' | 'failed';
export type LogLine = { t: number; tag: string; text: string; tone?: 'copy' | 'orig' | 'para' | 'muted' };
type Progress = { done: number; total: number; heading?: string };

export type RunState = {
  started: number;
  lastEvent: number;
  paperId: string | null;
  generator: ModelRef | null;
  brief: StepState;
  briefDegraded: boolean;
  retrieve: StepState;
  passages: number | null;
  literature: number | null;
  sections: Record<string, SectionState>;
  words: Record<string, number>;
  references: number | null;
  model1: 'running' | 'done' | 'failed';
  model2: 'waiting' | 'running' | 'done' | 'failed' | 'skipped';
  /** Model III: figures and tables, in parallel with Model I. */
  model3: 'waiting' | 'running' | 'done' | 'failed' | 'skipped';
  floats: { id: string; kind: 'figure' | 'table'; caption: string; section_key: string }[];
  placed: number;
  m2phase: string;
  scan: Progress | null;
  round: number;
  targets: number;
  rewritten: number;
  processed: number;
  flaggedBefore: number | null;
  flaggedNow: number | null;
  originality: Originality | null;
  log: LogLine[];
  done: boolean;
  error: string | null;
};

const DRAFT_KEYS = SECTIONS.filter((s) => s.key !== 'references').map((s) => s.key);

export const initialRun = (): RunState => ({
  started: Date.now(), lastEvent: Date.now(), paperId: null, generator: null,
  brief: 'pending', briefDegraded: false, retrieve: 'pending', passages: null, literature: null,
  sections: Object.fromEntries(SECTIONS.map((s) => [s.key, 'queued'])) as Record<string, SectionState>,
  words: {}, references: null, model1: 'running', model2: 'waiting', model3: 'waiting', floats: [], placed: 0, m2phase: '', scan: null,
  round: 0, targets: 0, rewritten: 0, processed: 0,
  flaggedBefore: null, flaggedNow: null, originality: null, log: [], done: false, error: null,
});

const allWriting = (s: RunState) => ({
  ...s.sections,
  ...Object.fromEntries(DRAFT_KEYS.filter((k) => s.sections[k] === 'queued').map((k) => [k, 'writing'])),
}) as Record<string, SectionState>;

/** Reducer for /generate and /deplagiarize stream events. */
export function applyEvent(prev: RunState, event: string, d: any): RunState {
  const s = { ...prev, lastEvent: Date.now() };
  const log = (tag: string, text: string, tone?: LogLine['tone']) => [...s.log, { t: Date.now(), tag, text, tone }];
  switch (event) {
    case 'start':
      return { ...s, paperId: d.paper_id, generator: d.generator ?? null, log: log('model I', `run started on ${d.generator?.model ?? 'the generator'}`) };
    case 'message': {
      const words = d.content ? String(d.content).trim().split(/\s+/).length : 0;
      const ok = d.status === 'generated';
      const refs = d.section_key === 'references';
      return {
        ...s,
        // Older servers send no 'draft' stage: the first section implies it.
        sections: { ...(refs ? s.sections : allWriting(s)), [d.section_key]: ok ? 'generated' : 'failed' },
        words: refs ? s.words : { ...s.words, [d.section_key]: words },
        references: refs && ok ? d.citations?.references ?? null : s.references,
        log: log(refs ? 'cite' : 'draft',
          ok
            ? refs ? `${d.citations?.references ?? 0} references built, ${d.citations?.verified ?? 0} verified` : `${d.heading} · ${words} words`
            : `${d.heading} failed: ${d.error ?? 'unknown error'}`,
          ok ? undefined : 'copy'),
      };
    }
    case 'figures': {
      const floats = (d.items ?? []).map((it: any) => ({ id: it.id, kind: it.kind, caption: it.caption, section_key: it.section_key }));
      const placed = (d.placement?.placed ?? []).length || floats.length;
      return { ...s, floats, placed };
    }
    case 'stage':
      switch (d.stage) {
        case 'figures': {
          if (d.status === 'running') return { ...s, model3: 'running', log: log('model III', 'designing figures and tables in parallel') };
          if (d.status === 'skipped') return { ...s, model3: 'skipped' };
          if (d.status === 'failed') return { ...s, model3: 'failed', log: log('model III', `no figures: ${d.error ?? 'the plan failed'}`, 'para') };
          if (d.status === 'done') {
            const f = d.figures ?? 0, t = d.tables ?? 0;
            return {
              ...s, model3: 'done',
              log: log('model III', f + t
                ? `placed ${f} figure${f === 1 ? '' : 's'} and ${t} table${t === 1 ? '' : 's'} in the text`
                : 'nothing worth a figure or table', f + t ? 'orig' : 'muted'),
            };
          }
          return s;
        }
        case 'brief':
          if (d.status === 'running') return { ...s, brief: 'running', log: log('brief', 'structuring your answers into a brief') };
          if (d.status === 'done') return {
            ...s, brief: 'done', briefDegraded: !!d.degraded,
            log: log('brief', d.degraded ? 'model slow: answers mapped directly' : `brief ready in ${((d.ms ?? 0) / 1000).toFixed(1)}s`, d.degraded ? 'para' : undefined),
          };
          return { ...s, brief: 'skipped' };
        case 'retrieve':
          if (d.status === 'running') return { ...s, brief: s.brief === 'pending' ? 'skipped' : s.brief, retrieve: 'running', log: log('retrieve', 'searching 82 papers and open literature') };
          return { ...s, retrieve: 'done', passages: d.passages ?? null, literature: d.literature ?? null, log: log('retrieve', `${d.passages ?? 0} passages · ${d.literature ?? 0} recent works`) };
        case 'draft':
          return { ...s, retrieve: 'done', sections: allWriting(s), log: log('model I', `drafting ${DRAFT_KEYS.length} sections in parallel`) };
        case 'model1':
          return { ...s, model1: d.status === 'done' ? 'done' : s.model1 };
        case 'model2':
          if (d.status === 'running') return { ...s, model2: 'running', m2phase: 'detecting', log: log('model II', d.mode === 'check' ? 'checking originality (rewrite off)' : 'taking over: detect, rewrite, verify') };
          if (d.status === 'done') return { ...s, model2: 'done', scan: null, originality: d.originality, flaggedNow: d.originality?.flagged ?? s.flaggedNow, log: log('model II', `done · ${d.originality?.rewritten ?? 0} sentences rewritten`, 'orig') };
          if (d.status === 'failed') return { ...s, model2: 'failed', log: log('model II', `failed: ${d.error}`, 'copy') };
          if (d.status === 'skipped') return { ...s, model2: 'skipped' };
          return s;
        default:
          return s;
      }
    case 'originality': {
      const p = d.phase;
      const scan = typeof d.total === 'number' ? { done: d.done ?? 0, total: d.total, heading: d.heading } : s.scan;
      if (p === 'detecting') return { ...s, model2: 'running', m2phase: 'detecting', scan };
      if (p === 'detected') return { ...s, m2phase: 'planning', scan: null, flaggedBefore: d.summary.flagged, flaggedNow: d.summary.flagged, log: log('detect', `${d.summary.flagged}% of ${d.summary.words} words flagged`, d.summary.flagged > 5 ? 'copy' : 'orig') };
      if (p === 'planned') return { ...s, m2phase: 'rewriting', round: d.round, targets: d.targets, processed: 0, log: log('plan', `round ${d.round}: ${d.targets} sentence${d.targets === 1 ? '' : 's'} to rewrite`) };
      if (p === 'rewrote') {
        const c: Change = d.change;
        const ok = c.status === 'rewritten';
        return {
          ...s, processed: d.done, rewritten: s.rewritten + (ok ? 1 : 0),
          log: log('rewrite', ok
            ? `${c.heading} · source sim ${(c.before.similarity ?? 1).toFixed(2)} → ${(c.after.source_similarity ?? 0).toFixed(2)}`
            : `${c.heading} · kept original (${c.reason || c.status})`, ok ? 'orig' : 'para'),
        };
      }
      if (p === 'verifying') return { ...s, m2phase: 'verifying', scan };
      if (p === 'verified') return { ...s, m2phase: 'verified', scan: null, flaggedNow: d.summary.flagged, log: log('verify', `re-check: ${d.summary.flagged}% flagged`, 'orig') };
      return s;
    }
    case 'done':
      return { ...s, done: true, paperId: d.paper_id ?? s.paperId, originality: d.originality ?? s.originality, log: log('done', 'paper saved') };
    case 'error':
      return { ...s, error: d.message ?? 'Generation failed', paperId: d.paper_id ?? s.paperId, log: log('error', d.message ?? 'failed', 'copy') };
    default:
      return s;
  }
}

/* ------------------------------------------------------------------ derived */

type Stage = { key: string; label: string; icon: typeof Circle; state: StepState; note: string; share: number; part: number };

function stages(run: RunState): Stage[] {
  const drafted = DRAFT_KEYS.filter((k) => run.sections[k] === 'generated' || run.sections[k] === 'failed').length;
  const writing = DRAFT_KEYS.some((k) => run.sections[k] === 'writing');
  const draftDone = run.model1 === 'done' || drafted === DRAFT_KEYS.length;
  const refs = run.sections.references;
  const m2 = run.model2;
  const m2part = m2 === 'done' || m2 === 'skipped' ? 1
    : run.m2phase === 'detecting' ? 0.3 * (run.scan ? run.scan.done / Math.max(1, run.scan.total) : 0)
      : run.m2phase === 'planning' ? 0.32
        : run.m2phase === 'rewriting' ? 0.35 + 0.45 * (run.processed / Math.max(1, run.targets))
          : run.m2phase === 'verifying' ? 0.8 + 0.2 * (run.scan ? run.scan.done / Math.max(1, run.scan.total) : 0)
            : run.m2phase === 'verified' ? 0.98 : 0;
  const flagged = run.flaggedBefore !== null
    ? `${run.flaggedBefore}%${run.flaggedNow !== null && run.flaggedNow !== run.flaggedBefore ? ` → ${run.flaggedNow}%` : ''} flagged`
    : '';
  return [
    {
      key: 'brief', label: 'Brief', icon: FileText, share: 8,
      state: run.brief === 'skipped' ? 'done' : run.brief === 'pending' && run.paperId ? 'running' : run.brief,
      part: run.brief === 'done' || run.brief === 'skipped' ? 1 : 0,
      note: run.brief === 'skipped' ? 'reviewed' : run.brief === 'done' ? run.briefDegraded ? 'mapped directly' : 'structured' : 'structuring',
    },
    {
      key: 'retrieve', label: 'Retrieve', icon: Library, share: 6, state: run.retrieve,
      part: run.retrieve === 'done' ? 1 : 0,
      note: run.passages !== null ? `${run.passages} passages` : 'corpus + literature',
    },
    {
      key: 'draft', label: 'Draft', icon: Sparkles, share: 46,
      state: draftDone ? 'done' : writing || drafted ? 'running' : 'pending',
      part: drafted / DRAFT_KEYS.length, note: `${drafted}/${DRAFT_KEYS.length} sections`,
    },
    {
      key: 'cite', label: 'Cite', icon: BookOpenCheck, share: 6,
      state: refs === 'generated' ? 'done' : refs === 'failed' ? 'failed' : draftDone ? 'running' : 'pending',
      part: refs === 'generated' || refs === 'failed' ? 1 : 0,
      note: run.references !== null ? `${run.references} references` : 'verify sources',
    },
    {
      key: 'originality', label: 'Originality', icon: ScanSearch, share: 30,
      state: m2 === 'done' || m2 === 'skipped' ? 'done' : m2 === 'failed' ? 'failed' : m2 === 'running' ? 'running' : 'pending',
      part: m2part, note: flagged || (m2 === 'skipped' ? 'skipped' : 'Model II'),
    },
    {
      key: 'saved', label: 'Saved', icon: Check, share: 4, state: run.done ? 'done' : 'pending', part: run.done ? 1 : 0,
      note: run.done ? 'ready' : 'library',
    },
  ];
}

function useNow(stop: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { if (stop) return; const t = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(t); }, [stop]);
  return now;
}

const clock = (ms: number) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

function AnimatedNumber({ value, className = '' }: { value: number; className?: string }) {
  const spring = useSpring(value, { stiffness: 90, damping: 22 });
  const text = useTransform(spring, (v) => Math.round(v).toString());
  useEffect(() => { spring.set(value); }, [spring, value]);
  return <motion.span className={className}>{text}</motion.span>;
}

/* --------------------------------------------------------------- components */

function Track({ list, live }: { list: Stage[]; live: boolean }) {
  const doneCount = list.filter((s) => s.state === 'done').length;
  const activeIdx = list.findIndex((s) => s.state === 'running');
  const fill = Math.min(1, (activeIdx >= 0 ? activeIdx + list[activeIdx].part : doneCount) / (list.length - 1));
  return (
    <div className="relative">
      {/* rail */}
      <div className="absolute left-[8.33%] right-[8.33%] top-[22px] hidden h-px bg-white/[0.07] md:block" />
      <motion.div
        className="absolute left-[8.33%] top-[22px] hidden h-px origin-left md:block"
        style={{ width: '83.34%', background: 'linear-gradient(90deg, var(--color-violet), var(--color-lavender), var(--color-orig))' }}
        initial={{ scaleX: 0 }} animate={{ scaleX: fill }} transition={{ type: 'spring', stiffness: 60, damping: 20 }}
      >
        {live && <span className="beam absolute -top-[3px] right-0 h-[7px] w-24" />}
      </motion.div>
      <ol className="relative grid grid-cols-3 gap-y-6 md:grid-cols-6">
        {list.map((s, i) => {
          const Icon = s.icon;
          const active = s.state === 'running';
          const done = s.state === 'done';
          const failed = s.state === 'failed';
          return (
            <motion.li key={s.key} className="flex flex-col items-center text-center"
              initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.05 * i, duration: 0.5 }}>
              <div className="relative grid h-11 w-11 place-items-center">
                {active && <span className="absolute inset-0 animate-ping-slow rounded-full bg-lavender/25" />}
                <motion.span
                  layout
                  className={`relative grid h-11 w-11 place-items-center rounded-full border backdrop-blur transition-colors duration-500 ${
                    done ? 'border-orig/40 bg-orig/[0.12] text-orig'
                      : failed ? 'border-copy/40 bg-copy/10 text-copy'
                        : active ? 'border-lavender/60 bg-ink-800 text-white shadow-[0_0_24px_-4px_rgba(192,183,232,0.6)]'
                          : 'border-white/[0.08] bg-ink-850 text-lavender/35'}`}
                >
                  <AnimatePresence mode="wait" initial={false}>
                    <motion.span key={s.state} initial={{ scale: 0.4, opacity: 0, rotate: -30 }} animate={{ scale: 1, opacity: 1, rotate: 0 }} exit={{ scale: 0.4, opacity: 0 }} transition={{ type: 'spring', stiffness: 420, damping: 22 }}>
                      {done ? <Check className="h-4 w-4" /> : failed ? <X className="h-4 w-4" /> : active ? <Loader2 className="h-4 w-4 animate-spin" /> : <Icon className="h-4 w-4" />}
                    </motion.span>
                  </AnimatePresence>
                </motion.span>
              </div>
              <p className={`mt-3 text-[12.5px] font-medium ${done || active ? 'text-white' : 'text-lavender/45'}`}>{s.label}</p>
              <p className={`mt-0.5 font-mono text-[10.5px] ${active ? 'shimmer-text' : 'text-lavender/40'}`}>{s.note}</p>
            </motion.li>
          );
        })}
      </ol>
    </div>
  );
}

function Bar({ value, tone = 'lavender' }: { value: number; tone?: 'lavender' | 'orig' }) {
  return (
    <div className="h-1 overflow-hidden rounded-full bg-white/[0.05]">
      <motion.div
        className={`relative h-full overflow-hidden rounded-full ${tone === 'orig' ? 'bg-orig' : 'bg-lavender'}`}
        animate={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }} transition={{ type: 'spring', stiffness: 70, damping: 20 }}
      >
        <span className="beam absolute inset-y-0 right-0 w-16" />
      </motion.div>
    </div>
  );
}

function Burst() {
  return (
    <span aria-hidden className="pointer-events-none absolute inset-0">
      {Array.from({ length: 14 }).map((_, i) => {
        const a = (i / 14) * Math.PI * 2;
        return (
          <motion.span key={i} className={`absolute left-1/2 top-1/2 h-1.5 w-1.5 rounded-full ${i % 3 === 0 ? 'bg-orig' : i % 3 === 1 ? 'bg-lavender' : 'bg-para'}`}
            initial={{ x: 0, y: 0, opacity: 1, scale: 1 }}
            animate={{ x: Math.cos(a) * 64, y: Math.sin(a) * 64, opacity: 0, scale: 0.3 }}
            transition={{ duration: 1.1, ease: [0.16, 1, 0.3, 1], delay: 0.15 }} />
        );
      })}
    </span>
  );
}

const PHASES = [['detecting', 'Detect'], ['planning', 'Plan'], ['rewriting', 'Rewrite'], ['verifying', 'Verify']] as const;

export default function RunConsole({ run, topic, onOpen, onRetry, rewriter }: {
  run: RunState; topic: string; onOpen: () => void; onRetry?: () => void; rewriter?: string;
}) {
  const finished = run.done || !!run.error;
  const now = useNow(finished);
  const logRef = useRef<HTMLDivElement>(null);
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: 'smooth' }); }, [run.log.length]);

  const list = useMemo(() => stages(run), [run]);
  const pct = Math.round(list.reduce((a, s) => a + s.share * (s.state === 'done' ? 1 : s.part), 0));
  const drafted = DRAFT_KEYS.filter((k) => run.sections[k] === 'generated').length;
  const totalWords = Object.values(run.words).reduce((a, b) => a + b, 0);
  const quiet = !finished && now - run.lastEvent > 45_000;
  const phaseIdx = run.model2 === 'done' ? 4 : run.m2phase === 'verified' ? 3 : PHASES.findIndex(([k]) => k === run.m2phase);
  const elapsed = clock((finished ? run.lastEvent : now) - run.started);

  return (
    <div className="space-y-5">
      {/* ------------------------------------------------ status + track */}
      <div className="glow-card relative overflow-hidden rounded-3xl p-6 md:p-8">
        <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-60" />
        <div className="relative">
          <div className="mb-8 flex flex-wrap items-end justify-between gap-6">
            <div>
              <div className="flex items-center gap-2">
                <span className={`h-1.5 w-1.5 rounded-full ${run.done ? 'bg-orig' : run.error ? 'bg-copy' : 'animate-pulse-dot bg-lavender'}`} />
                <span className="label-mono">{run.done ? 'Complete' : run.error ? 'Stopped' : 'Live'} · {elapsed}</span>
              </div>
              <p className="mt-3 max-w-xl text-[14px] leading-relaxed text-lavender/60">
                {run.done ? 'Drafted, cited and checked for originality. Every section is saved in your library.'
                  : run.error ? run.error
                    : 'Both models are working. You can leave this page; the run keeps going and saves to your library.'}
              </p>
            </div>
            <div className="text-right">
              <p className="font-display text-[64px] leading-[0.85] text-white"><AnimatedNumber value={pct} /><span className="text-[28px] text-lavender/45">%</span></p>
              <p className="mt-2 font-mono text-[10.5px] uppercase tracking-wider text-lavender/40">overall</p>
            </div>
          </div>
          <Track list={list} live={!finished} />
          <AnimatePresence>
            {quiet && (
              <motion.p initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }}
                className="mt-6 rounded-xl border border-para/20 bg-para/[0.05] px-4 py-3 text-[12.5px] text-para/90">
                Still working, last update {Math.round((now - run.lastEvent) / 1000)} s ago. The free server is slow on long sections; the connection is alive and the run keeps saving.
              </motion.p>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* ------------------------------------------------ done hero */}
      <AnimatePresence>
        {(run.done || (run.error && run.paperId)) && (
          <motion.div initial={{ opacity: 0, y: 16, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}
            className="surface relative overflow-hidden rounded-3xl p-6 md:p-8">
            <div aria-hidden className="absolute -right-24 -top-24 h-72 w-72 rounded-full bg-orig/10 blur-3xl" />
            <div className="relative flex flex-wrap items-center gap-6">
              <div className="relative grid h-16 w-16 shrink-0 place-items-center rounded-2xl border border-orig/30 bg-orig/10 text-orig">
                {run.done && <Burst />}
                {run.done ? <Check className="h-7 w-7" /> : <FileText className="h-7 w-7" />}
              </div>
              <div className="min-w-[220px] flex-1">
                <p className="font-display text-[30px] leading-tight text-white">{run.done ? 'Ready to read, edit and export.' : 'Part of your paper was saved.'}</p>
                <p className="mt-1 text-[13.5px] text-lavender/55">{topic}</p>
              </div>
              <Button onClick={onOpen} size="lg">Open the paper <ArrowRight className="h-4 w-4" /></Button>
            </div>
            <dl className="relative mt-7 grid grid-cols-2 gap-px overflow-hidden rounded-2xl border hairline bg-white/[0.04] md:grid-cols-4">
              {[
                ['Sections', `${drafted}/${DRAFT_KEYS.length}`],
                ['Words', totalWords.toLocaleString()],
                ['References', run.references ?? '—'],
                ['Flagged', run.flaggedBefore !== null ? `${run.flaggedBefore}% → ${run.flaggedNow ?? run.flaggedBefore}%` : '—'],
              ].map(([k, v]) => (
                <div key={k} className="bg-ink-850/80 px-5 py-4">
                  <dt className="label-mono !text-[10px]">{k}</dt>
                  <dd className="mt-1 font-display text-[24px] text-white">{v}</dd>
                </div>
              ))}
            </dl>
          </motion.div>
        )}
      </AnimatePresence>

      {run.error && !run.paperId && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-copy/25 bg-copy/[0.05] p-5">
          <p className="text-[13.5px] text-copy">{run.error}</p>
          {onRetry && <Button variant="outline" onClick={onRetry}><RotateCcw className="h-4 w-4" />Try again</Button>}
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-[1.25fr_1fr]">
        <div className="space-y-5">
          {/* ------------------------------------------------ Model I */}
          <div className="surface rounded-2xl p-6">
            <div className="mb-5 flex items-center justify-between">
              <div>
                <p className="label-mono">Model I · drafting</p>
                <p className="mt-1 font-mono text-[11px] text-lavender/40">{run.generator?.model ?? '…'}</p>
              </div>
              <span className="font-display text-3xl text-white"><AnimatedNumber value={drafted} /><span className="text-lg text-lavender/40">/{DRAFT_KEYS.length}</span></span>
            </div>
            <div className="mb-5"><Bar value={drafted / DRAFT_KEYS.length} /></div>
            <ul className="grid gap-x-4 gap-y-1.5 sm:grid-cols-2">
              {SECTIONS.map((s) => {
                const st = run.sections[s.key];
                return (
                  <li key={s.key} className={`relative flex items-center gap-2.5 overflow-hidden rounded-lg px-2.5 py-1.5 text-[13px] transition-colors duration-500 ${st === 'generated' ? 'bg-white/[0.025]' : ''}`}>
                    {st === 'writing' && <span aria-hidden className="sweep absolute inset-0" />}
                    <span className="relative grid h-4 w-4 place-items-center">
                      <AnimatePresence mode="wait" initial={false}>
                        <motion.span key={st} initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0, opacity: 0 }} transition={{ type: 'spring', stiffness: 500, damping: 25 }}>
                          {st === 'generated' ? <Check className="h-3.5 w-3.5 text-orig" /> : st === 'failed' ? <X className="h-3.5 w-3.5 text-copy" />
                            : st === 'writing' ? <Loader2 className="h-3.5 w-3.5 animate-spin text-lavender" /> : <Circle className="h-2 w-2 text-lavender/25" />}
                        </motion.span>
                      </AnimatePresence>
                    </span>
                    <span className={`relative ${st === 'generated' ? 'text-white' : 'text-lavender/50'}`}>{s.heading}</span>
                    {run.words[s.key] ? <motion.span initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="relative ml-auto font-mono text-[10.5px] text-lavender/35">{run.words[s.key]}w</motion.span> : null}
                  </li>
                );
              })}
            </ul>
          </div>

          {/* ------------------------------------------------ Model III */}
          <div className={`surface rounded-2xl p-6 transition-opacity duration-500 ${run.model3 === 'waiting' || run.model3 === 'skipped' ? 'opacity-55' : ''}`}>
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="label-mono">Model III · figures &amp; tables</p>
                <p className="mt-1 font-mono text-[11px] text-lavender/40">runs alongside Model I · placed by relevance</p>
              </div>
              <span className="flex items-center gap-2 text-[12.5px]">
                {run.model3 === 'running' && <><Loader2 className="h-3.5 w-3.5 animate-spin text-lavender" /><span className="text-lavender/70">designing</span></>}
                {run.model3 === 'done' && <><Check className="h-3.5 w-3.5 text-orig" /><span className="text-white">{run.floats.length} placed</span></>}
                {run.model3 === 'failed' && <><X className="h-3.5 w-3.5 text-para" /><span className="text-para">none</span></>}
                {run.model3 === 'skipped' && <span className="text-lavender/45">off</span>}
              </span>
            </div>
            {run.floats.length > 0 && (
              <ul className="mt-4 space-y-1.5">
                {run.floats.map((f) => (
                  <li key={f.id} className="flex items-center gap-2.5 text-[12.5px]">
                    {f.kind === 'table' ? <Table2 className="h-3.5 w-3.5 shrink-0 text-lavender/60" /> : <Workflow className="h-3.5 w-3.5 shrink-0 text-lavender/60" />}
                    <span className="truncate text-lavender-soft/85">{f.caption}</span>
                    <span className="ml-auto shrink-0 font-mono text-[10.5px] text-lavender/35">{SECTIONS.find((x) => x.key === f.section_key)?.heading ?? f.section_key}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* ------------------------------------------------ Model II */}
          <div className={`surface rounded-2xl p-6 transition-opacity duration-500 ${run.model2 === 'waiting' ? 'opacity-55' : ''}`}>
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <p className="label-mono">Model II · originality</p>
                <p className="mt-1 font-mono text-[11px] text-lavender/40">{rewriter ?? 'rewriter'} · detector plagiarism-2</p>
              </div>
              <div className="flex items-end gap-4 text-right">
                <div><p className="font-mono text-[10px] uppercase text-lavender/40">before</p><p className="font-display text-2xl text-copy">{run.flaggedBefore !== null ? `${run.flaggedBefore}%` : '—'}</p></div>
                <div><p className="font-mono text-[10px] uppercase text-lavender/40">now</p><p className="font-display text-2xl text-orig">{run.flaggedNow !== null ? `${run.flaggedNow}%` : '—'}</p></div>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {PHASES.map(([k, label], i) => {
                const active = i === phaseIdx && run.model2 === 'running';
                const done = i < phaseIdx || run.model2 === 'done';
                const prog = active && (k === 'detecting' || k === 'verifying') && run.scan ? run.scan
                  : active && k === 'rewriting' && run.targets ? { done: run.processed, total: run.targets } : null;
                return (
                  <div key={k} className={`relative overflow-hidden rounded-xl border px-3 py-3 transition-colors duration-500 ${active ? 'border-lavender/40 bg-lavender/[0.06]' : done ? 'border-orig/25 bg-orig/[0.04]' : 'hairline'}`}>
                    <div className="flex items-center gap-2">
                      {active ? <Loader2 className="h-3 w-3 animate-spin text-lavender" /> : done ? <Check className="h-3 w-3 text-orig" /> : <Circle className="h-2 w-2 text-lavender/25" />}
                      <span className={`text-[12.5px] ${active || done ? 'text-white' : 'text-lavender/45'}`}>{label}</span>
                    </div>
                    {prog ? (
                      <div className="mt-2.5 space-y-1.5">
                        <Bar value={prog.done / Math.max(1, prog.total)} />
                        <p className="truncate font-mono text-[10px] text-lavender/50">{prog.done}/{prog.total}{'heading' in prog && prog.heading ? ` · ${prog.heading}` : k === 'rewriting' ? ` · round ${run.round}` : ''}</p>
                      </div>
                    ) : k === 'rewriting' && done && run.targets > 0 ? (
                      <p className="mt-1.5 font-mono text-[10px] text-lavender/50">{run.rewritten} rewritten</p>
                    ) : null}
                  </div>
                );
              })}
            </div>
            {run.model2 === 'done' && run.originality && (
              <p className="mt-4 text-[13px] text-lavender/65">
                {run.originality.rewritten} sentence{run.originality.rewritten === 1 ? '' : 's'} rewritten
                {run.originality.unresolved ? `, ${run.originality.unresolved} left for your review` : ''}, over {run.originality.rounds} round{run.originality.rounds === 1 ? '' : 's'}.
              </p>
            )}
          </div>
        </div>

        {/* ------------------------------------------------ log */}
        <div className="surface-solid flex min-h-[420px] flex-col overflow-hidden rounded-2xl lg:max-h-[640px]">
          <div className="flex items-center justify-between border-b hairline px-5 py-3">
            <span className="flex items-center gap-2">
              <span className="flex gap-1.5"><i className="h-2.5 w-2.5 rounded-full bg-copy/60" /><i className="h-2.5 w-2.5 rounded-full bg-para/60" /><i className="h-2.5 w-2.5 rounded-full bg-orig/60" /></span>
              <span className="label-mono ml-2">Run log</span>
            </span>
            <span className="font-mono text-[12px] text-lavender/60">{elapsed}</span>
          </div>
          <div ref={logRef} className="flex-1 space-y-1.5 overflow-y-auto px-5 py-4 font-mono text-[12px] leading-relaxed">
            <p className="text-lavender/35">$ kraper generate &quot;{topic.slice(0, 60)}{topic.length > 60 ? '…' : ''}&quot;</p>
            <AnimatePresence initial={false}>
              {run.log.map((l, i) => (
                <motion.p key={i} initial={{ opacity: 0, x: -6, filter: 'blur(4px)' }} animate={{ opacity: 1, x: 0, filter: 'blur(0px)' }} transition={{ duration: 0.35 }} className="flex gap-3">
                  <span className="w-16 shrink-0 text-lavender/30">{new Date(l.t).toLocaleTimeString([], { hour12: false })}</span>
                  <span className="w-16 shrink-0 text-violet">{l.tag}</span>
                  <span className={l.tone === 'copy' ? 'text-copy' : l.tone === 'orig' ? 'text-orig' : l.tone === 'para' ? 'text-para' : 'text-lavender-soft/80'}>{l.text}</span>
                </motion.p>
              ))}
            </AnimatePresence>
            {!finished && <span className="inline-block h-3.5 w-2 animate-pulse bg-lavender/70" />}
          </div>
          {run.done && (
            <div className="border-t hairline p-4">
              <Button onClick={onOpen} variant="subtle" className="w-full"><Wand2 className="h-4 w-4" />Review the rewrites in the paper</Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
