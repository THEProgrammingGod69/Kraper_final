'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, X, Loader2, ArrowRight, Circle, Workflow, Table2 } from 'lucide-react';
import { SECTIONS } from '@/lib/sections';
import Button from '@/components/ui/Button';
import type { Change, ModelRef, Originality } from '@/lib/types';

export type SectionState = 'queued' | 'writing' | 'generated' | 'failed';
export type LogLine = { t: number; tag: string; text: string; tone?: 'copy' | 'orig' | 'para' | 'muted' };

export type RunState = {
  started: number;
  paperId: string | null;
  generator: ModelRef | null;
  sections: Record<string, SectionState>;
  words: Record<string, number>;
  model1: 'running' | 'done' | 'failed';
  model2: 'waiting' | 'running' | 'done' | 'failed' | 'skipped';
  /** Model III: figures and tables, in parallel with Model I. */
  model3: 'waiting' | 'running' | 'done' | 'failed' | 'skipped';
  floats: { id: string; kind: 'figure' | 'table'; caption: string; section_key: string }[];
  placed: number;
  m2phase: string;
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

export const initialRun = (): RunState => ({
  started: Date.now(), paperId: null, generator: null,
  sections: Object.fromEntries(SECTIONS.map((s) => [s.key, 'queued'])) as Record<string, SectionState>,
  words: {}, model1: 'running', model2: 'waiting', model3: 'waiting', floats: [], placed: 0, m2phase: '', round: 0, targets: 0, rewritten: 0, processed: 0,
  flaggedBefore: null, flaggedNow: null, originality: null, log: [], done: false, error: null,
});

/** Reducer for /generate and /deplagiarize stream events. */
export function applyEvent(s: RunState, event: string, d: any): RunState {
  const log = (tag: string, text: string, tone?: LogLine['tone']) => [...s.log, { t: Date.now(), tag, text, tone }];
  switch (event) {
    case 'start':
      return {
        ...s, paperId: d.paper_id, generator: d.generator ?? null,
        sections: Object.fromEntries(SECTIONS.map((x) => [x.key, x.key === 'references' ? 'queued' : 'writing'])) as Record<string, SectionState>,
        log: log('model I', `drafting with ${d.generator?.model ?? 'the generator'}`),
      };
    case 'message': {
      const words = d.content ? String(d.content).trim().split(/\s+/).length : 0;
      return {
        ...s,
        sections: { ...s.sections, [d.section_key]: d.status === 'generated' ? 'generated' : 'failed' },
        words: { ...s.words, [d.section_key]: words },
        log: log(d.section_key === 'references' ? 'cite' : 'draft',
          d.status === 'generated'
            ? d.section_key === 'references'
              ? `${d.citations?.references ?? 0} references built, ${d.citations?.verified ?? 0} verified`
              : `${d.heading} · ${words} words`
            : `${d.heading} failed: ${d.error ?? 'unknown error'}`,
          d.status === 'generated' ? undefined : 'copy'),
      };
    }
    case 'figures': {
      const floats = (d.items ?? []).map((it: any) => ({ id: it.id, kind: it.kind, caption: it.caption, section_key: it.section_key }));
      const placed = (d.placement?.placed ?? []).length || floats.length;
      return { ...s, floats, placed };
    }
    case 'stage':
      if (d.stage === 'model1') return { ...s, model1: d.status === 'done' ? 'done' : s.model1 };
      if (d.stage === 'figures') {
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
      if (d.status === 'running') return { ...s, model2: 'running', m2phase: 'detecting', log: log('model II', d.mode === 'check' ? 'checking originality (rewrite off)' : 'taking over: detect, rewrite, verify') };
      if (d.status === 'done') return { ...s, model2: 'done', originality: d.originality, flaggedNow: d.originality?.flagged ?? s.flaggedNow, log: log('model II', `done · ${d.originality?.rewritten ?? 0} sentences rewritten`, 'orig') };
      if (d.status === 'failed') return { ...s, model2: 'failed', log: log('model II', `failed: ${d.error}`, 'copy') };
      if (d.status === 'skipped') return { ...s, model2: 'skipped' };
      return s;
    case 'originality': {
      const p = d.phase;
      if (p === 'detecting') return { ...s, model2: 'running', m2phase: 'detecting' };
      if (p === 'detected') return { ...s, m2phase: 'planning', flaggedBefore: d.summary.flagged, flaggedNow: d.summary.flagged, log: log('detect', `${d.summary.flagged}% of ${d.summary.words} words flagged`, d.summary.flagged > 5 ? 'copy' : 'orig') };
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
      if (p === 'verifying') return { ...s, m2phase: 'verifying' };
      if (p === 'verified') return { ...s, m2phase: 'verified', flaggedNow: d.summary.flagged, log: log('verify', `re-check: ${d.summary.flagged}% flagged`, 'orig') };
      return s;
    }
    case 'done':
      return { ...s, done: true, paperId: d.paper_id ?? s.paperId, originality: d.originality ?? s.originality, log: log('done', 'paper saved') };
    case 'error':
      return { ...s, error: d.message ?? 'Generation failed', log: log('error', d.message ?? 'failed', 'copy') };
    default:
      return s;
  }
}

function useElapsed(start: number, stop: boolean) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (stop) return; const t = setInterval(() => setNow(Date.now()), 250); return () => clearInterval(t); }, [stop]);
  const s = Math.floor((now - start) / 1000);
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

function StatusIcon({ s }: { s: SectionState }) {
  if (s === 'generated') return <Check className="h-3.5 w-3.5 text-orig" />;
  if (s === 'failed') return <X className="h-3.5 w-3.5 text-copy" />;
  if (s === 'writing') return <Loader2 className="h-3.5 w-3.5 animate-spin text-lavender" />;
  return <Circle className="h-2 w-2 text-lavender/25" />;
}

const PHASES = [
  ['detecting', 'Detect'], ['planning', 'Plan'], ['rewriting', 'Rewrite'], ['verifying', 'Verify'],
] as const;

export default function RunConsole({ run, topic, onOpen, rewriter }: { run: RunState; topic: string; onOpen: () => void; rewriter?: string }) {
  const elapsed = useElapsed(run.started, run.done || !!run.error);
  const logRef = useRef<HTMLDivElement>(null);
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: 'smooth' }); }, [run.log.length]);

  const drafted = SECTIONS.filter((s) => run.sections[s.key] === 'generated').length;
  const phaseIdx = useMemo(() => {
    if (run.model2 === 'done') return 4;
    const i = PHASES.findIndex(([k]) => k === run.m2phase);
    return run.m2phase === 'verified' ? 3 : i;
  }, [run.m2phase, run.model2]);

  return (
    <div className="grid gap-5 lg:grid-cols-[1.25fr_1fr]">
      <div className="space-y-5">
        {/* Model I */}
        <div className="surface rounded-2xl p-6">
          <div className="mb-5 flex items-center justify-between">
            <div>
              <p className="label-mono">Model I · drafting</p>
              <p className="mt-1 font-mono text-[11px] text-lavender/40">{run.generator?.model ?? '…'}</p>
            </div>
            <span className="font-display text-3xl text-white">{drafted}<span className="text-lg text-lavender/40">/12</span></span>
          </div>
          <div className="mb-5 h-1 overflow-hidden rounded-full bg-white/[0.05]">
            <motion.div className="h-full bg-lavender" animate={{ width: `${(drafted / 12) * 100}%` }} transition={{ duration: 0.6 }} />
          </div>
          <ul className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
            {SECTIONS.map((s) => (
              <li key={s.key} className="flex items-center gap-2.5 text-[13px]">
                <span className="grid h-4 w-4 place-items-center"><StatusIcon s={run.sections[s.key]} /></span>
                <span className={run.sections[s.key] === 'generated' ? 'text-white' : 'text-lavender/50'}>{s.heading}</span>
                {run.words[s.key] ? <span className="ml-auto font-mono text-[10.5px] text-lavender/35">{run.words[s.key]}w</span> : null}
              </li>
            ))}
          </ul>
        </div>

        {/* Model III */}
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

        {/* Model II */}
        <div className={`surface rounded-2xl p-6 transition-opacity duration-500 ${run.model2 === 'waiting' ? 'opacity-55' : ''}`}>
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <p className="label-mono">Model II · de-plagiarizing</p>
              <p className="mt-1 font-mono text-[11px] text-lavender/40">{rewriter ?? 'rewriter'} · checker plagiarism-2</p>
            </div>
            <div className="flex items-end gap-4 text-right">
              <div><p className="font-mono text-[10px] uppercase text-lavender/40">flagged before</p><p className="font-display text-2xl text-copy">{run.flaggedBefore !== null ? `${run.flaggedBefore}%` : '—'}</p></div>
              <div><p className="font-mono text-[10px] uppercase text-lavender/40">now</p><p className="font-display text-2xl text-orig">{run.flaggedNow !== null ? `${run.flaggedNow}%` : '—'}</p></div>
            </div>
          </div>
          <div className="grid grid-cols-4 gap-2">
            {PHASES.map(([k, label], i) => {
              const active = i === phaseIdx && run.model2 === 'running';
              const done = i < phaseIdx || run.model2 === 'done';
              return (
                <div key={k} className={`rounded-xl border px-3 py-3 transition-colors duration-500 ${active ? 'border-lavender/40 bg-lavender/[0.06]' : done ? 'border-orig/25 bg-orig/[0.04]' : 'hairline'}`}>
                  <div className="flex items-center gap-2">
                    {active ? <Loader2 className="h-3 w-3 animate-spin text-lavender" /> : done ? <Check className="h-3 w-3 text-orig" /> : <Circle className="h-2 w-2 text-lavender/25" />}
                    <span className={`text-[12.5px] ${active || done ? 'text-white' : 'text-lavender/45'}`}>{label}</span>
                  </div>
                  {k === 'rewriting' && run.targets > 0 && (
                    <p className="mt-1.5 font-mono text-[10.5px] text-lavender/50">{run.processed}/{run.targets} · round {run.round}</p>
                  )}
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

      {/* Log */}
      <div className="surface-solid flex min-h-[420px] flex-col overflow-hidden rounded-2xl">
        <div className="flex items-center justify-between border-b hairline px-5 py-3">
          <span className="label-mono">Run log</span>
          <span className="font-mono text-[12px] text-lavender/60">{elapsed}</span>
        </div>
        <div ref={logRef} className="flex-1 space-y-1.5 overflow-y-auto px-5 py-4 font-mono text-[12px] leading-relaxed">
          <p className="text-lavender/35">$ kraper generate &quot;{topic.slice(0, 60)}{topic.length > 60 ? '…' : ''}&quot;</p>
          <AnimatePresence initial={false}>
            {run.log.map((l, i) => (
              <motion.p key={i} initial={{ opacity: 0, x: -4 }} animate={{ opacity: 1, x: 0 }} className="flex gap-3">
                <span className="w-16 shrink-0 text-lavender/30">{new Date(l.t).toLocaleTimeString([], { hour12: false })}</span>
                <span className="w-16 shrink-0 text-violet">{l.tag}</span>
                <span className={l.tone === 'copy' ? 'text-copy' : l.tone === 'orig' ? 'text-orig' : l.tone === 'para' ? 'text-para' : 'text-lavender-soft/80'}>{l.text}</span>
              </motion.p>
            ))}
          </AnimatePresence>
          {!run.done && !run.error && <span className="inline-block h-3.5 w-2 animate-pulse bg-lavender/70" />}
        </div>
        {(run.done || run.error) && (
          <div className="border-t hairline p-4">
            {run.error && !run.paperId ? (
              <p className="text-[13px] text-copy">{run.error}</p>
            ) : (
              <Button onClick={onOpen} className="w-full">Open the paper <ArrowRight className="h-4 w-4" /></Button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
