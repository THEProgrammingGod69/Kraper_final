'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import CodeMirror, { type ReactCodeMirrorRef } from '@uiw/react-codemirror';
import { autocompletion, startCompletion } from '@codemirror/autocomplete';
import { lintGutter } from '@codemirror/lint';
import { Prec } from '@codemirror/state';
import { EditorView, keymap } from '@codemirror/view';
import {
  AlertTriangle, AtSign, Bold, CheckCircle2, ChevronDown, Code2, Columns2, Download, FileCode2, FileText, Hash, Heading,
  Italic, List, ListOrdered, Loader2, Play, RotateCcw, Sigma, Table2, TerminalSquare, WrapText, XCircle, Zap,
} from 'lucide-react';
import TypesetView from '@/components/paper/TypesetView';
import { api, ApiError, type LatexDiagnostic, type LatexRefusal, type LatexSave } from '@/lib/api';
import { exportLatex } from '@/lib/export';
import {
  gotoLine, insertBlock, latexCompletions, latexLanguage, latexTheme, showDiagnostics, sourceOutline, wrap,
} from '@/lib/latexEditor';
import type { FormattingMode, PaperDetail } from '@/lib/types';

type Layout = 'split' | 'editor' | 'pdf';
type Last = { ok: boolean; changed: string[]; at: number; message?: string };

const draftKey = (id: string, mode: FormattingMode) => `kraper.latex-draft.${id}.${mode}`;
const PREFS = 'kraper.latex-prefs';

function readPrefs(): { live: boolean; wrap: boolean; layout: Layout } {
  try { return { live: true, wrap: true, layout: 'split', ...JSON.parse(localStorage.getItem(PREFS) || '{}') }; }
  catch { return { live: true, wrap: true, layout: 'split' }; }
}

/**
 * The LaTeX view of a paper, Overleaf style: the whole .tex source of the
 * IEEE / Springer paper in an editor, next to the typeset PDF. Recompile
 * (Ctrl+S) sends the source to the server, which checks it, applies only the
 * parts that changed to the paper, and the PDF is typeset again. While typing,
 * the source is checked (not saved) after each pause; problems show in the
 * gutter and the log with their line numbers. Unsaved edits are kept in this
 * browser as a draft.
 */
export default function LatexWorkbench({ id, paper, mode, onSaved, onToast }: {
  id: string; paper: PaperDetail; mode: FormattingMode;
  onSaved: (detail: PaperDetail, result: LatexSave) => void;
  onToast: (msg: string, tone: 'ok' | 'err') => void;
}) {
  const cm = useRef<ReactCodeMirrorRef>(null);
  const [source, setSource] = useState('');
  const [saved, setSaved] = useState('');
  const [origin, setOrigin] = useState<'saved' | 'generated' | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [compiling, setCompiling] = useState(false);
  const [checking, setChecking] = useState(false);
  const [diags, setDiags] = useState<LatexDiagnostic[]>([]);
  const [last, setLast] = useState<Last | null>(null);
  const [showLog, setShowLog] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [pdfRev, setPdfRev] = useState(0);
  const [prefs, setPrefs] = useState(() => (typeof window === 'undefined' ? { live: true, wrap: true, layout: 'split' as Layout } : readPrefs()));
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [flash, setFlash] = useState<Last | null>(null);
  const checkedFor = useRef('');

  useEffect(() => {
    if (!flash) return;
    const t = setTimeout(() => setFlash(null), 4500);
    return () => clearTimeout(t);
  }, [flash]);

  const dirty = source !== saved;
  const errors = diags.filter((d) => d.severity === 'error');
  const warnings = diags.filter((d) => d.severity !== 'error');
  const outline = useMemo(() => sourceOutline(source), [source]);
  const view = () => cm.current?.view;

  useEffect(() => { localStorage.setItem(PREFS, JSON.stringify(prefs)); }, [prefs]);

  // Load the source for this paper and format.
  const load = useCallback(async (fresh = false) => {
    setLoading(true); setLoadError(null);
    try {
      const r = await api.latex(id, mode, fresh);
      if (!fresh) setSaved(r.latex);
      setSource(r.latex);
      setOrigin(r.source);
      setDiags([]); checkedFor.current = r.latex;
      const kept = localStorage.getItem(draftKey(id, mode));
      setDraft(!fresh && kept && kept !== r.latex ? kept : null);
    } catch (e) { setLoadError((e as Error).message); }
    finally { setLoading(false); }
  }, [id, mode]);
  useEffect(() => { load(); }, [load]);

  // Keep unsaved edits as a draft in this browser.
  useEffect(() => {
    if (loading) return;
    const t = setTimeout(() => {
      if (dirty) localStorage.setItem(draftKey(id, mode), source);
      else localStorage.removeItem(draftKey(id, mode));
    }, 500);
    return () => clearTimeout(t);
  }, [source, dirty, id, mode, loading]);

  // Warn before leaving with unsaved edits.
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  // Live check: after a pause in typing, the server checks the source without saving it.
  useEffect(() => {
    if (!prefs.live || loading || compiling || source === checkedFor.current || !source.trim()) return;
    const ctrl = new AbortController();
    const t = setTimeout(async () => {
      setChecking(true);
      try {
        const r = await api.saveLatex(id, source, mode, true, ctrl.signal);
        setDiags(r.warnings);
      } catch (e) {
        if (e instanceof ApiError && e.status === 422) {
          const d = e.data as LatexRefusal;
          setDiags([...(d.errors ?? []), ...(d.warnings ?? [])]);
        }
      } finally {
        checkedFor.current = source;
        if (!ctrl.signal.aborted) setChecking(false);
      }
    }, 1400);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [source, prefs.live, loading, compiling, id, mode]);

  // Diagnostics into the editor gutter.
  useEffect(() => { const v = view(); if (v) showDiagnostics(v, diags); }, [diags, source]);

  const compile = useCallback(async () => {
    if (compiling || loading) return;
    setCompiling(true);
    try {
      const r = await api.saveLatex(id, source, mode);
      setDiags(r.warnings); setSaved(source); setOrigin('saved'); setDraft(null);
      checkedFor.current = source;
      localStorage.removeItem(draftKey(id, mode));
      const done = { ok: true, changed: r.changed, at: Date.now() };
      setLast(done); setFlash(done);
      setPdfRev((n) => n + 1);
      if (r.paper) onSaved(r.paper, r);
      if (r.warnings.length) setShowLog(true);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        const d = e.data as LatexRefusal;
        const all = [...(d.errors ?? []), ...(d.warnings ?? [])];
        setDiags(all); setShowLog(true);
        setLast({ ok: false, changed: [], at: Date.now(), message: d.message });
        const first = d.errors?.[0];
        const v = view();
        if (first && v) gotoLine(v, first.line);
      } else {
        setLast({ ok: false, changed: [], at: Date.now(), message: (e as Error).message });
        onToast((e as Error).message, 'err');
      }
    } finally { setCompiling(false); }
  }, [compiling, loading, id, source, mode, onSaved, onToast]);

  const compileRef = useRef(compile);
  compileRef.current = compile;

  // Ctrl/Cmd+S anywhere in the workbench recompiles instead of saving the web page.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); compileRef.current(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const extensions = useMemo(() => [
    latexLanguage,
    latexTheme,
    lintGutter(),
    autocompletion({ override: [latexCompletions], icons: true, activateOnTyping: true }),
    Prec.highest(keymap.of([
      { key: 'Mod-s', preventDefault: true, run: () => { compileRef.current(); return true; } },
      { key: 'Mod-Enter', preventDefault: true, run: () => { compileRef.current(); return true; } },
      { key: 'Mod-b', preventDefault: true, run: (v) => { wrap(v, '\\textbf{', '}'); return true; } },
      { key: 'Mod-i', preventDefault: true, run: (v) => { wrap(v, '\\emph{', '}'); return true; } },
    ])),
    ...(prefs.wrap ? [EditorView.lineWrapping] : []),
  ], [prefs.wrap]);

  const act = (fn: (v: EditorView) => void) => () => { const v = view(); if (v) fn(v); };
  const tools: { icon: typeof Bold; label: string; run: () => void; sep?: boolean }[] = [
    { icon: Bold, label: 'Bold (Ctrl+B)', run: act((v) => wrap(v, '\\textbf{', '}')) },
    { icon: Italic, label: 'Italic (Ctrl+I)', run: act((v) => wrap(v, '\\emph{', '}')) },
    { icon: Code2, label: 'Monospace', run: act((v) => wrap(v, '\\texttt{', '}')) },
    { icon: Sigma, label: 'Inline math', run: act((v) => wrap(v, '$', '$')), sep: true },
    { icon: FileCode2, label: 'Equation', run: act((v) => insertBlock(v, '\\begin{equation}\n\t|%SEL%\n\\end{equation}')) },
    { icon: Heading, label: 'Subsection', run: act((v) => insertBlock(v, '\\subsection{|%SEL%}')), sep: true },
    { icon: List, label: 'Bullet list', run: act((v) => insertBlock(v, '\\begin{itemize}\n\t\\item |%SEL%\n\\end{itemize}')) },
    { icon: ListOrdered, label: 'Numbered list', run: act((v) => insertBlock(v, '\\begin{enumerate}\n\t\\item |%SEL%\n\\end{enumerate}')) },
    { icon: Table2, label: 'Table', run: act((v) => insertBlock(v, '\\begin{tabular}{lc}\n\\hline\n|Method & Score \\\\\n\\hline\nOurs & 0.00 \\\\\n\\hline\n\\end{tabular}')) },
    { icon: AtSign, label: 'Cite a reference', run: act((v) => { wrap(v, '\\cite{', '}'); startCompletion(v); }), sep: true },
    { icon: Hash, label: 'Refer to a figure or table', run: act((v) => { wrap(v, '\\ref{', '}'); startCompletion(v); }) },
  ];

  const status = compiling ? { tone: 'busy', text: 'Compiling…' }
    : errors.length ? { tone: 'err', text: `${errors.length} error${errors.length === 1 ? '' : 's'}` }
      : dirty ? { tone: 'dirty', text: 'Unsaved changes' }
        : { tone: 'ok', text: origin === 'saved' ? 'Saved' : 'In sync with the paper' };

  const editorPane = (
    <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border hairline bg-ink-900">
      {loading && (
        <div className="absolute inset-0 z-10 grid place-items-center bg-ink-900/80 backdrop-blur-sm">
          <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/70"><Loader2 className="h-4 w-4 animate-spin" />loading the {mode === 'IEEE' ? 'IEEEtran' : 'llncs'} source…</p>
        </div>
      )}
      {loadError && !loading && (
        <div className="absolute inset-0 z-10 grid place-items-center bg-ink-900/90">
          <div className="text-center">
            <p className="text-[14px] text-white">Could not load the LaTeX source</p>
            <p className="mt-1 text-[12.5px] text-copy">{loadError}</p>
            <button onClick={() => load()} className="mt-4 rounded-lg border hairline px-3 py-1.5 text-[12.5px] text-lavender hover:text-white">Try again</button>
          </div>
        </div>
      )}
      <AnimatePresence>
        {draft && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden border-b border-para/25 bg-para/[0.07]">
            <div className="flex flex-wrap items-center gap-3 px-4 py-2 text-[12px] text-para">
              <AlertTriangle className="h-3.5 w-3.5" />
              <span className="flex-1">This browser kept edits you had not compiled.</span>
              <button onClick={() => { setSource(draft); setDraft(null); }} className="rounded-md bg-para/15 px-2.5 py-1 text-para hover:bg-para/25">Restore them</button>
              <button onClick={() => { localStorage.removeItem(draftKey(id, mode)); setDraft(null); }} className="rounded-md px-2.5 py-1 text-para/70 hover:text-para">Discard</button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      <div className="min-h-0 flex-1">
        <CodeMirror
          ref={cm}
          value={source}
          onChange={setSource}
          height="100%"
          style={{ height: '100%' }}
          theme="none"
          extensions={extensions}
          basicSetup={{ autocompletion: false, foldGutter: true, highlightActiveLine: true, tabSize: 2, searchKeymap: true }}
          aria-label="LaTeX source"
        />
      </div>
      {/* log drawer */}
      <div className="border-t hairline bg-ink-850/80">
        <button onClick={() => setShowLog((s) => !s)} className="flex w-full items-center gap-3 px-4 py-2 text-left font-mono text-[11px] text-lavender/60 hover:text-white">
          <TerminalSquare className="h-3.5 w-3.5" />
          <span>Logs</span>
          <span className={errors.length ? 'text-copy' : 'text-lavender/35'}>{errors.length} error{errors.length === 1 ? '' : 's'}</span>
          <span className={warnings.length ? 'text-para' : 'text-lavender/35'}>{warnings.length} warning{warnings.length === 1 ? '' : 's'}</span>
          {checking && <span className="flex items-center gap-1 text-lavender/45"><Loader2 className="h-3 w-3 animate-spin" />checking</span>}
          <span className="ml-auto truncate text-lavender/40">
            {last ? (last.ok
              ? `compiled ${new Date(last.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · ${last.changed.length ? `updated ${last.changed.join(', ')}` : 'no changes to the paper'}`
              : last.message) : ''}
          </span>
          <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showLog ? '' : 'rotate-180'}`} />
        </button>
        <AnimatePresence initial={false}>
          {showLog && (
            <motion.ul initial={{ height: 0 }} animate={{ height: 'auto' }} exit={{ height: 0 }} transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
              className="max-h-44 overflow-y-auto">
              {diags.length === 0 && <li className="px-4 pb-3 font-mono text-[11.5px] text-lavender/40">No problems found.</li>}
              {diags.map((d, i) => (
                <motion.li key={`${d.line}-${i}`} initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: Math.min(i, 10) * 0.025 }}>
                  <button onClick={act((v) => gotoLine(v, d.line))} className="flex w-full items-start gap-2.5 px-4 py-1.5 text-left text-[12px] hover:bg-white/[0.03]">
                    {d.severity === 'error' ? <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-copy" /> : <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-para" />}
                    <span className="w-14 shrink-0 font-mono text-[11px] text-lavender/45">line {d.line}</span>
                    <span className={d.severity === 'error' ? 'text-copy/90' : 'text-lavender-soft/80'}>{d.message}</span>
                  </button>
                </motion.li>
              ))}
            </motion.ul>
          )}
        </AnimatePresence>
      </div>
    </div>
  );

  return (
    <div className="flex flex-col gap-3">
      {/* toolbar */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border hairline bg-ink-850/70 px-2.5 py-2 backdrop-blur">
        <motion.button whileTap={{ scale: 0.96 }} onClick={compile} disabled={compiling || loading}
          className="btn-shine flex h-8 items-center gap-2 rounded-lg bg-lavender px-3 text-[13px] font-medium text-ink-900 shadow-[0_10px_30px_-12px_rgba(192,183,232,0.6)] transition-colors hover:bg-mist disabled:opacity-60">
          {compiling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}Recompile
          <kbd className="rounded bg-ink-900/15 px-1.5 font-mono text-[10px]">Ctrl S</kbd>
        </motion.button>
        <motion.span key={status.text} initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }}
          className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-[11px] ${status.tone === 'err' ? 'bg-copy/10 text-copy' : status.tone === 'dirty' ? 'bg-para/10 text-para' : status.tone === 'busy' ? 'bg-white/[0.05] text-lavender' : 'bg-orig/10 text-orig'}`}>
          {status.tone === 'ok' ? <CheckCircle2 className="h-3 w-3" /> : status.tone === 'busy' ? <Loader2 className="h-3 w-3 animate-spin" /> : <span className={`h-1.5 w-1.5 rounded-full ${status.tone === 'err' ? 'bg-copy' : 'bg-para animate-pulse'}`} />}
          {status.text}
        </motion.span>

        <div className="mx-1 hidden h-5 w-px bg-white/10 md:block" />
        <div className="flex flex-wrap items-center gap-0.5">
          {tools.map((tl) => (
            <span key={tl.label} className="flex items-center">
              {tl.sep && <span className="mx-1 h-4 w-px bg-white/[0.08]" />}
              <motion.button whileHover={{ y: -1 }} whileTap={{ scale: 0.9 }} onClick={tl.run} title={tl.label} aria-label={tl.label}
                className="grid h-7 w-7 place-items-center rounded-md text-lavender/60 transition-colors hover:bg-white/[0.06] hover:text-white">
                <tl.icon className="h-3.5 w-3.5" />
              </motion.button>
            </span>
          ))}
        </div>

        <div className="relative">
          <button onClick={() => setOutlineOpen((o) => !o)} className="flex h-7 items-center gap-1 rounded-md px-2 text-[12px] text-lavender/60 hover:bg-white/[0.06] hover:text-white">
            Jump to<ChevronDown className="h-3 w-3" />
          </button>
          <AnimatePresence>
            {outlineOpen && (
              <motion.ul initial={{ opacity: 0, y: -6, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -6, scale: 0.98 }} transition={{ duration: 0.16 }}
                onMouseLeave={() => setOutlineOpen(false)}
                className="absolute left-0 top-9 z-40 max-h-80 w-64 overflow-y-auto rounded-xl border hairline bg-ink-800 p-1 shadow-2xl">
                {outline.map((o) => (
                  <li key={o.line}>
                    <button onClick={() => { const v = view(); if (v) gotoLine(v, o.line); setOutlineOpen(false); }}
                      className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[12px] text-lavender-soft/80 hover:bg-white/[0.06] hover:text-white"
                      style={{ paddingLeft: 8 + o.level * 14 }}>
                      <span className="truncate">{o.title}</span><span className="ml-auto font-mono text-[10px] text-lavender/35">{o.line}</span>
                    </button>
                  </li>
                ))}
                {!outline.length && <li className="px-2 py-1.5 text-[12px] text-lavender/40">No sections</li>}
              </motion.ul>
            )}
          </AnimatePresence>
        </div>

        <div className="ml-auto flex items-center gap-1">
          <button onClick={() => setPrefs({ ...prefs, live: !prefs.live })} title="Check the source while you type (nothing is saved until you recompile)"
            className={`flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px] transition-colors ${prefs.live ? 'bg-white/[0.06] text-white' : 'text-lavender/50 hover:text-white'}`}>
            <Zap className={`h-3 w-3 ${prefs.live ? 'text-para' : ''}`} />Live check
          </button>
          <button onClick={() => setPrefs({ ...prefs, wrap: !prefs.wrap })} title="Wrap long lines"
            className={`grid h-7 w-7 place-items-center rounded-md transition-colors ${prefs.wrap ? 'bg-white/[0.06] text-white' : 'text-lavender/50 hover:text-white'}`}>
            <WrapText className="h-3.5 w-3.5" />
          </button>
          <div className="relative flex items-center gap-0.5 rounded-lg border hairline p-0.5">
            {([['editor', FileCode2, 'Source only'], ['split', Columns2, 'Source and PDF'], ['pdf', FileText, 'PDF only']] as const).map(([k, Icon, label]) => (
              <button key={k} onClick={() => setPrefs({ ...prefs, layout: k })} title={label} aria-label={label}
                className={`relative grid h-6 w-7 place-items-center rounded-md text-[12px] ${prefs.layout === k ? 'text-white' : 'text-lavender/50 hover:text-white'}`}>
                {prefs.layout === k && <motion.span layoutId="latex-layout-pill" className="absolute inset-0 rounded-md bg-white/[0.09]" transition={{ type: 'spring', stiffness: 500, damping: 36 }} />}
                <Icon className="relative h-3.5 w-3.5" />
              </button>
            ))}
          </div>
          <button onClick={() => exportLatex(paper.paper.title, source, mode)} title="Download the .tex"
            className="grid h-7 w-7 place-items-center rounded-md text-lavender/60 hover:bg-white/[0.06] hover:text-white"><Download className="h-3.5 w-3.5" /></button>
          {confirmReset ? (
            <span className="flex items-center gap-1 rounded-md bg-copy/10 px-2 py-0.5 text-[12px] text-copy">
              Replace the editor text with a fresh source?
              <button onClick={() => { setConfirmReset(false); load(true); }} className="rounded px-1.5 font-medium hover:bg-copy/15">Yes</button>
              <button onClick={() => setConfirmReset(false)} className="rounded px-1.5 text-copy/70 hover:text-copy">No</button>
            </span>
          ) : (
            <button onClick={() => setConfirmReset(true)} title="Start again from the source generated from the paper"
              className="grid h-7 w-7 place-items-center rounded-md text-lavender/60 hover:bg-white/[0.06] hover:text-white"><RotateCcw className="h-3.5 w-3.5" /></button>
          )}
        </div>
      </div>

      {/* panes */}
      <div className={`grid gap-3 ${prefs.layout === 'split' ? 'lg:grid-cols-2' : ''}`}>
        <AnimatePresence initial={false} mode="popLayout">
          {prefs.layout !== 'pdf' && (
            <motion.div key="editor" layout initial={{ opacity: 0, x: -16 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -16 }}
              transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
              className="flex h-[calc(100vh-12.5rem)] min-h-[560px] flex-col">
              {editorPane}
            </motion.div>
          )}
          {prefs.layout !== 'editor' && (
            <motion.div key="pdf" layout initial={{ opacity: 0, x: 16 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 16 }}
              transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }} className="min-w-0">
              <TypesetView id={id} mode={mode} revision={pdfRev} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <AnimatePresence>
        {flash && (
          <motion.div key={flash.at} initial={{ opacity: 0, y: 12, scale: 0.96 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 12 }}
            transition={{ type: 'spring', stiffness: 380, damping: 28 }}
            className="pointer-events-none fixed bottom-6 right-6 z-50 flex items-center gap-2.5 rounded-xl border border-orig/25 bg-ink-850/95 px-4 py-2.5 text-[13px] text-white shadow-2xl backdrop-blur-xl">
            <motion.span initial={{ scale: 0, rotate: -40 }} animate={{ scale: 1, rotate: 0 }} transition={{ type: 'spring', stiffness: 500, damping: 18, delay: 0.08 }}>
              <CheckCircle2 className="h-4 w-4 text-orig" />
            </motion.span>
            {flash.changed.length ? <>Recompiled · updated <span className="text-orig">{flash.changed.join(', ')}</span></> : 'Recompiled · the paper was already up to date'}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
