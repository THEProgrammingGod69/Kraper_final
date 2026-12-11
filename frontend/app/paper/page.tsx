'use client';

import { AnimatePresence, motion, useScroll, useSpring } from 'framer-motion';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Braces, Eye, EyeOff, FileText, Loader2, PenLine, Sparkles, X } from 'lucide-react';
import Button from '@/components/ui/Button';
import Inspector, { type Tab } from '@/components/paper/Inspector';
import PaperSheet, { type Layers, floatCtx, marksFor, modeOf, sectionNumber } from '@/components/paper/PaperSheet';
import TypesetView from '@/components/paper/TypesetView';
import { applyEvent, initialRun, type RunState } from '@/components/studio/RunConsole';
import { api, stream, ApiError } from '@/lib/api';
import { useEngine } from '@/lib/engine';
import { exportDocx, exportLatex, exportMarkdown, exportPdf } from '@/lib/export';
import { FORMATS, type FormattingMode, type PaperDetail } from '@/lib/types';

/** The editor bundle (CodeMirror) loads only when the LaTeX view is opened. */
const LatexWorkbench = dynamic(() => import('@/components/paper/LatexWorkbench'), {
  ssr: false,
  loading: () => (
    <div className="grid h-[60vh] place-items-center">
      <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/60"><Loader2 className="h-4 w-4 animate-spin" />opening the LaTeX editor…</p>
    </div>
  ),
});

type View = 'review' | 'typeset' | 'latex';
const VIEWS = [['review', 'Review', PenLine], ['latex', 'LaTeX', Braces], ['typeset', 'Typeset PDF', FileText]] as const;
const viewFrom = (v: string | null): View => (v === 'latex' || v === 'typeset' ? v : 'review');

function Toast({ msg, tone, onClose }: { msg: string; tone: 'ok' | 'err'; onClose: () => void }) {
  // The parent passes a new onClose on every render; keep the timer tied to the message instead.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => { const t = setTimeout(() => close.current(), 5200); return () => clearTimeout(t); }, [msg]);
  return (
    <motion.div initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 16 }}
      className={`fixed bottom-6 left-1/2 z-50 flex -translate-x-1/2 items-center gap-3 rounded-xl border px-4 py-3 text-[13px] shadow-2xl backdrop-blur-xl ${tone === 'ok' ? 'border-orig/25 bg-ink-850/90 text-white' : 'border-copy/30 bg-ink-850/90 text-copy'}`}>
      {msg}<button onClick={onClose} className="text-lavender/50 hover:text-white"><X className="h-3.5 w-3.5" /></button>
    </motion.div>
  );
}

/** Live strip shown while Model II runs on an existing paper. */
function LiveModelTwo({ run }: { run: RunState }) {
  const scan = run.scan ? ` ${run.scan.done}/${run.scan.total}${run.scan.heading ? ` · ${run.scan.heading}` : ''}` : '';
  const label = run.m2phase === 'rewriting' ? `Rewriting ${run.processed}/${run.targets}` : run.m2phase === 'verifying' || run.m2phase === 'verified' ? `Verifying rewrites${scan}` : run.m2phase === 'planning' ? 'Planning targets' : `Detecting overlap${scan}`;
  const scanned = run.scan ? run.scan.done / Math.max(1, run.scan.total) : 0;
  const pct = run.m2phase === 'detecting' ? 4 + 26 * scanned
    : run.m2phase === 'planning' ? 32
      : run.m2phase === 'rewriting' ? 35 + 50 * (run.processed / Math.max(1, run.targets))
        : run.m2phase === 'verifying' ? 85 + 15 * scanned : 98;
  return (
    <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }} className="overflow-hidden border-b hairline">
      <div className="px-5 py-4">
        <div className="flex items-center justify-between">
          <span className="flex items-center gap-2 text-[13px] text-white"><Loader2 className="h-3.5 w-3.5 animate-spin text-lavender" />Model II · {label}</span>
          <span className="font-mono text-[11px] text-lavender/50">
            {run.flaggedBefore !== null && <><span className="text-copy">{run.flaggedBefore}%</span> → <span className="text-orig">{run.flaggedNow}%</span></>}
          </span>
        </div>
        <div className="mt-3 h-1 overflow-hidden rounded-full bg-white/[0.05]">
          <motion.div className="h-full bg-gradient-to-r from-violet to-lavender" animate={{ width: `${pct}%` }} transition={{ duration: 0.5 }} />
        </div>
        <p className="mt-2 truncate font-mono text-[10.5px] text-lavender/40">{run.log[run.log.length - 1]?.text ?? 'starting…'}</p>
      </div>
    </motion.div>
  );
}

function Workspace() {
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get('id');
  const status = useEngine((s) => s.status);
  const config = useEngine((s) => s.config);
  const [paper, setPaper] = useState<PaperDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('originality');
  const [layers, setLayers] = useState<Layers>({ flagged: true, rewrites: true });
  const [busy, setBusy] = useState<null | 'deplag' | 'check'>(null);
  const [run, setRun] = useState<RunState | null>(null);
  const [toast, setToast] = useState<{ msg: string; tone: 'ok' | 'err' } | null>(null);
  const [active, setActive] = useState<string>('abstract');
  const [view, setViewState] = useState<View>(() => viewFrom(params.get('view')));
  const setView = (v: View) => {
    setViewState(v);
    if (id) window.history.replaceState(null, '', `/paper/?id=${id}${v === 'review' ? '' : `&view=${v}`}`);
  };
  const [switching, setSwitching] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const { scrollYProgress } = useScroll();
  const progress = useSpring(scrollYProgress, { stiffness: 220, damping: 32, restDelta: 0.001 });

  const load = useCallback(async () => {
    if (!id) return;
    try { setPaper(await api.paper(id)); setError(null); }
    catch (e) { setError(e instanceof ApiError && e.status === 404 ? 'This paper does not exist, or it belongs to another browser.' : (e as Error).message); }
  }, [id]);

  useEffect(() => { if (status === 'online') load(); }, [status, load]);
  useEffect(() => () => abort.current?.abort(), []);

  // Section the reader is on, for the outline.
  useEffect(() => {
    if (!paper) return;
    const els = [...document.querySelectorAll<HTMLElement>('[id^="sec-"]')];
    const io = new IntersectionObserver((entries) => {
      const vis = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (vis[0]) setActive(vis[0].target.id.slice(4));
    }, { rootMargin: '-20% 0px -65% 0px' });
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [paper, view]);

  const jump = (key: string) => document.getElementById(`sec-${key}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });

  const save = async (key: string, content: string) => {
    if (!id || !paper) return;
    await api.saveSection(id, key, content);
    setPaper({ ...paper, sections: paper.sections.map((s) => (s.section_key === key ? { ...s, content, status: 'edited' } : s)) });
    setToast({ msg: 'Section saved. Re-run the check to update its score.', tone: 'ok' });
  };

  const deplag = async () => {
    if (!id) return;
    setBusy('deplag'); setTab('originality');
    let r: RunState = { ...initialRun(), model1: 'done', model2: 'running', m2phase: 'detecting' };
    setRun(r);
    abort.current = new AbortController();
    let failed: string | null = null;
    try {
      await stream(`/papers/${id}/deplagiarize`, {}, ({ event, data }) => {
        if (event === 'error') failed = data?.message ?? 'Model II failed';
        r = applyEvent(r, event, data);
        setRun(r);
      }, abort.current.signal);
      if (failed) throw new Error(failed);
      await load();
      setTab('rewrites');
      setToast({ msg: `Model II rewrote ${r.rewritten} sentence${r.rewritten === 1 ? '' : 's'}.`, tone: 'ok' });
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setToast({ msg: (e as Error).message, tone: 'err' });
    } finally { setBusy(null); setRun(null); }
  };

  const check = async () => {
    if (!id || !paper) return;
    setBusy('check');
    try { const report = await api.check(id); setPaper({ ...paper, report }); setToast({ msg: `Checked: ${report.summary.flagged}% flagged.`, tone: 'ok' }); }
    catch (e) { setToast({ msg: (e as Error).message, tone: 'err' }); }
    finally { setBusy(null); }
  };

  const mode: FormattingMode = paper ? modeOf(paper) : 'IEEE';

  const changeMode = async (next: FormattingMode) => {
    if (!id || !paper || next === mode) return;
    setSwitching(true);
    try {
      await api.setFormat(id, next);
      setPaper({ ...paper, paper: { ...paper.paper, formatting_mode: next } });
    } catch (e) { setToast({ msg: (e as Error).message, tone: 'err' }); }
    finally { setSwitching(false); }
  };

  const doExport = async (kind: 'tex' | 'docx' | 'md' | 'pdf') => {
    if (!paper || !id) return;
    try {
      if (kind === 'md') exportMarkdown(paper, mode);
      else if (kind === 'docx') await exportDocx(paper, mode);
      else if (kind === 'pdf') { const r = await api.pdf(id, mode); exportPdf(paper.paper.title, mode, r.blob); }
      else { const r = await api.format(id, mode); exportLatex(paper.paper.title, r.latex, mode); }
    } catch (e) { setToast({ msg: (e as Error).message, tone: 'err' }); }
  };

  const outline = useMemo(() => {
    if (!paper) return [];
    const m = modeOf(paper);
    return paper.sections.map((s) => {
      const n = marksFor(paper, s, { flagged: true, rewrites: false }).length;
      const rw = marksFor(paper, s, { flagged: false, rewrites: true }).length;
      return { key: s.section_key, heading: s.heading, roman: sectionNumber(s.section_key, m), flagged: n, rewrites: rw, empty: !s.content?.trim() };
    });
  }, [paper]);

  const floatCount = useMemo(() => {
    if (!paper) return { figures: 0, tables: 0 };
    const nums = Object.values(floatCtx(paper, modeOf(paper)).numbers);
    return { figures: nums.filter((n) => n.kind === 'figure').length, tables: nums.filter((n) => n.kind === 'table').length };
  }, [paper]);

  if (!id) {
    return <Centered title="No paper selected" body="Open one from your library, or start a new one."><Button href="/library/">Go to library</Button></Centered>;
  }
  if (error) {
    return <Centered title="Could not open this paper" body={error}><Button href="/library/" variant="outline">Back to library</Button></Centered>;
  }
  if (!paper) {
    return (
      <div className="grid min-h-[70vh] place-items-center">
        <div className="text-center">
          <Loader2 className="mx-auto h-6 w-6 animate-spin text-lavender" />
          <p className="mt-4 font-mono text-[12px] text-lavender/50">{status === 'online' ? 'opening paper…' : 'waiting for the research engine…'}</p>
        </div>
      </div>
    );
  }

  const words = paper.sections.reduce((n, s) => n + (s.content?.trim().split(/\s+/).filter(Boolean).length ?? 0), 0);

  return (
    <div className="pt-16">
      {/* toolbar */}
      <div className="sticky top-16 z-30 border-b hairline bg-ink-900/80 backdrop-blur-xl print:hidden">
        <div className="mx-auto flex h-14 max-w-[1680px] items-center gap-2 px-3 sm:gap-4 md:px-6">
          <button onClick={() => router.push('/library/')} className="grid h-8 w-8 place-items-center rounded-lg text-lavender/60 hover:bg-white/[0.04] hover:text-white" title="Library"><ArrowLeft className="h-4 w-4" /></button>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[14px] text-white">{paper.paper.title}</p>
            <p className="hidden truncate font-mono text-[10.5px] text-lavender/40 sm:block">
              {words.toLocaleString()} words · {paper.references.length} refs
              {floatCount.figures + floatCount.tables > 0 ? ` · ${floatCount.figures} fig · ${floatCount.tables} tab` : ''}
              {paper.metadata.model ? ` · ${paper.metadata.model}` : ''}
            </p>
          </div>
          <div className="flex items-center gap-1 rounded-xl border hairline p-1" role="tablist" aria-label="View">
            {VIEWS.map(([k, label, Icon]) => (
              <button key={k} role="tab" aria-selected={view === k} aria-label={label} title={label} onClick={() => setView(k)}
                className={`relative flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[12px] transition-colors ${view === k ? 'text-white' : 'text-lavender/50 hover:text-white'}`}>
                {view === k && <motion.span layoutId="paper-view-pill" className="absolute inset-0 rounded-lg bg-white/[0.09] shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]" transition={{ type: 'spring', stiffness: 480, damping: 36 }} />}
                <Icon className="relative h-3 w-3" /><span className="relative hidden sm:inline">{label}</span>
              </button>
            ))}
          </div>
          <label className="relative flex items-center" title="Paper format: changes numbering, layout, the PDF and the LaTeX">
            <span className="sr-only">Paper format</span>
            <select value={mode} disabled={switching} onChange={(e) => changeMode(e.target.value as FormattingMode)}
              className="focus-ring h-8 cursor-pointer appearance-none rounded-lg border hairline bg-ink-850 pl-3 pr-7 text-[12px] text-white disabled:opacity-60">
              {FORMATS.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
            </select>
            {switching ? <Loader2 className="pointer-events-none absolute right-2 h-3 w-3 animate-spin text-lavender" /> : <span className="pointer-events-none absolute right-2.5 text-[9px] text-lavender/50">▼</span>}
          </label>
          <div className={`hidden items-center gap-1 rounded-xl border hairline p-1 ${view === 'review' ? 'xl:flex' : ''}`}>
            {([['flagged', 'Flagged', 'bg-copy'], ['rewrites', 'Rewrites', 'bg-orig']] as const).map(([k, label, dot]) => (
              <button key={k} onClick={() => setLayers({ ...layers, [k]: !layers[k] })}
                className={`flex items-center gap-2 rounded-lg px-2.5 py-1 text-[12px] transition-colors ${layers[k] ? 'bg-white/[0.06] text-white' : 'text-lavender/45 hover:text-white'}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${dot} ${layers[k] ? '' : 'opacity-30'}`} />{label}
                {layers[k] ? <Eye className="h-3 w-3 opacity-50" /> : <EyeOff className="h-3 w-3 opacity-50" />}
              </button>
            ))}
          </div>
          <Button size="sm" onClick={deplag} loading={busy === 'deplag'} disabled={!!busy} aria-label="Run Model II" title="Run Model II"><Sparkles className="h-3.5 w-3.5" /><span className="hidden sm:inline">Run Model II</span></Button>
        </div>
        {view === 'review' && (
          <motion.div aria-hidden style={{ scaleX: progress }}
            className="absolute inset-x-0 -bottom-px h-[2px] origin-left bg-gradient-to-r from-violet via-lavender to-orig/80" />
        )}
      </div>

      <AnimatePresence mode="wait" initial={false}>
      {view === 'latex' ? (
        <motion.div key="latex" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }} className="mx-auto max-w-[1680px] px-4 py-5 md:px-6">
          <LatexWorkbench id={id} paper={paper} mode={mode}
            onSaved={(detail) => setPaper(detail)}
            onToast={(msg, tone) => setToast({ msg, tone })} />
        </motion.div>
      ) : (
      <motion.div key="workspace" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }}
        transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
        className="mx-auto grid max-w-[1680px] gap-6 px-4 py-8 md:px-6 lg:grid-cols-[minmax(0,1fr)_360px] xl:grid-cols-[190px_minmax(0,1fr)_380px] 2xl:grid-cols-[210px_minmax(0,1fr)_420px]">
        {/* outline */}
        <nav className="sticky top-[8.5rem] hidden h-[calc(100vh-10rem)] overflow-y-auto xl:block print:hidden">
          <p className="label-mono mb-4 px-2">Outline</p>
          <ul className="space-y-0.5">
            {outline.map((o) => (
              <li key={o.key}>
                <button onClick={() => jump(o.key)} className={`group flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12.5px] transition-colors ${active === o.key ? 'bg-white/[0.05] text-white' : o.empty ? 'text-lavender/25' : 'text-lavender/55 hover:text-white'}`}>
                  <span className="w-6 shrink-0 font-mono text-[10px] text-lavender/35">{o.roman}</span>
                  <span className="flex-1 truncate">{o.heading}</span>
                  {o.flagged > 0 && <span className="h-1.5 w-1.5 rounded-full bg-copy" title={`${o.flagged} flagged`} />}
                  {o.rewrites > 0 && <span className="h-1.5 w-1.5 rounded-full bg-orig" title={`${o.rewrites} rewritten`} />}
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-8 space-y-2 border-t hairline px-2 pt-5 text-[11px] text-lavender/45">
            <p className="flex items-center gap-2"><span className="h-2 w-4 rounded-sm bg-copy/50" />copied from a source</p>
            <p className="flex items-center gap-2"><span className="h-2 w-4 rounded-sm bg-para/50" />close paraphrase</p>
            <p className="flex items-center gap-2"><span className="h-2 w-4 rounded-sm bg-orig/60" />rewritten by Model II</p>
          </div>
        </nav>

        {/* paper */}
        <div className="min-w-0">
          <AnimatePresence mode="wait" initial={false}>
            {view === 'review' ? (
              <motion.div key="review" initial={{ opacity: 0, scale: 0.985 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.985 }} transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}>
                <PaperSheet paper={paper} layers={layers} onSave={save} />
                <p className="mt-6 text-center font-mono text-[10.5px] text-lavender/30 print:hidden">hover a section to edit it · LaTeX edits the whole source · Typeset PDF shows the final {FORMATS.find((f) => f.id === mode)?.label} layout</p>
              </motion.div>
            ) : (
              <motion.div key="typeset" initial={{ opacity: 0, scale: 0.985 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.985 }} transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}>
                <TypesetView id={id} mode={mode} revision={paper} />
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* inspector */}
        <aside className="surface h-[680px] overflow-hidden rounded-2xl lg:sticky lg:top-[8.5rem] lg:h-[calc(100vh-10rem)] print:hidden">
          <div className="flex h-full flex-col">
            <AnimatePresence>{run && <LiveModelTwo run={run} />}</AnimatePresence>
            <div className="min-h-0 flex-1">
              <Inspector paper={paper} mode={mode} tab={tab} setTab={setTab} busy={busy} onDeplag={deplag} onCheck={check} onJump={(k) => { setView('review'); setTimeout(() => jump(k), 60); }} onExport={doExport} />
            </div>
            {config?.pipeline && (
              <div className="border-t hairline px-5 py-2.5 font-mono text-[10px] text-lavender/35">
                rewriter {config.pipeline.rewriter.model} · target ≤ {config.pipeline.target_flagged}% flagged
              </div>
            )}
          </div>
        </aside>
      </motion.div>
      )}
      </AnimatePresence>

      <AnimatePresence>{toast && <Toast {...toast} onClose={() => setToast(null)} />}</AnimatePresence>
    </div>
  );
}

function Centered({ title, body, children }: { title: string; body: string; children?: React.ReactNode }) {
  return (
    <div className="grid min-h-[80vh] place-items-center px-6 pt-16">
      <div className="max-w-md text-center">
        <h1 className="font-display text-[40px] leading-tight text-white">{title}</h1>
        <p className="mt-3 text-[14px] text-lavender/55">{body}</p>
        <div className="mt-8 flex justify-center gap-3">{children}<Link href="/studio/" className="sr-only">New paper</Link></div>
      </div>
    </div>
  );
}

export default function PaperPage() {
  return <Suspense fallback={null}><Workspace /></Suspense>;
}
