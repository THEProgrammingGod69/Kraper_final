'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import {
  ArrowLeft, ArrowRight, Check, ChevronDown, Clock, Library, Plus, RotateCcw, Sparkles, Trash2, Wand2, Zap,
} from 'lucide-react';
import Button from '@/components/ui/Button';
import Choice from '@/components/ui/Choice';
import Toggle from '@/components/ui/Toggle';
import { Counter, Input, Label, Textarea } from '@/components/ui/Field';
import RunConsole, { applyEvent, initialRun, type RunState } from '@/components/studio/RunConsole';
import SampleCards from '@/components/studio/SampleCards';
import { EMPTY_DRAFT, useDraft } from '@/lib/draft';
import { useEngine, needsSignIn } from '@/lib/engine';
import { api, stream, ApiError } from '@/lib/api';
import {
  COMPLETION, EXPANDED_GROUPS, RESEARCH_TYPES, SAMPLE, answersKey, formAnswers, isHypothetical, missingForStep, suggestDomain,
} from '@/lib/questionnaire';
import { sampleById, type Sample } from '@/lib/samples';
import { FORMATS, type Draft, type ExpandedFields, type ExpandedKey, type FormattingMode } from '@/lib/types';

const STEPS = [
  { title: 'Your work', sub: 'Topic, problem, contribution' },
  { title: 'Method', sub: 'Approach, data, baselines' },
  { title: 'Findings', sub: 'Results and limits' },
  { title: 'Review', sub: 'Check the structured brief' },
  { title: 'Generate', sub: 'Both models, live' },
];

const ease = [0.16, 1, 0.3, 1] as const;

/** Elapsed seconds since `since` (null = stopped), ticking once a second. */
function useSeconds(since: number | null) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (since === null) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [since]);
  return since === null ? 0 : Math.max(0, Math.floor((now - since) / 1000));
}

export default function StudioPage() {
  const router = useRouter();
  const { draft, step, setStep, set, patch, expansion, setExpansion, deplagiarize, setDeplagiarize, format, setFormat, reset } = useDraft();
  const { config, userEmail } = useEngine();
  const [hydrated, setHydrated] = useState(false);
  const [showMissing, setShowMissing] = useState(false);
  const [expandingSince, setExpandingSince] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [run, setRun] = useState<RunState | null>(null);
  const [runSample, setRunSample] = useState<Sample | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const expandAbort = useRef<AbortController | null>(null);
  const lastRun = useRef<{ answers: Draft; expanded: ExpandedFields | null; sample: Sample | null } | null>(null);

  const expanding = expandingSince !== null;
  const running = !!run && !run.done && !run.error;
  const missing = step <= 2 ? missingForStep(step, draft) : [];
  const stepDone = (i: number) => i <= 2 && missingForStep(i, draft).length === 0;
  const key = answersKey(draft);
  const signInNeeded = needsSignIn(config, userEmail);

  useEffect(() => { setHydrated(true); }, []);
  useEffect(() => () => { abortRef.current?.abort(); expandAbort.current?.abort(); }, []);
  useEffect(() => { window.scrollTo({ top: 0, behavior: 'smooth' }); setShowMissing(false); }, [step]);

  const next = () => {
    if (missing.length) { setShowMissing(true); return; }
    setStep(step + 1);
  };

  /** Stream one generation run. `expanded` null = the server builds the brief itself. */
  const startRun = async (answers: Draft, expanded: ExpandedFields | null, sample: Sample | null = null) => {
    if (running) return;
    expandAbort.current?.abort();
    lastRun.current = { answers, expanded, sample };
    setRunSample(sample);
    setStep(4);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let state = initialRun();
    setRun(state);
    try {
      await stream('/generate', {
        authors: answers.authors, ...formAnswers(answers), ...(expanded ? { expanded } : {}), deplagiarize, formatting_mode: format,
      }, ({ event, data }) => { state = applyEvent(state, event, data); setRun(state); }, ctrl.signal);
      if (!state.done && !state.error) {
        state = { ...state, error: 'The connection closed early. Your paper may still be finishing; check the library.' };
        setRun(state);
      }
    } catch (e) {
      if ((e as Error).name === 'AbortError') return;
      state = { ...state, error: e instanceof ApiError ? e.message : 'Generation failed' };
      setRun(state);
    }
  };

  const generate = () => expansion && startRun(draft, expansion.fields);

  const launchSample = (sample: Sample) => {
    if (running) return;
    if (signInNeeded) { router.push(`/login/?next=${encodeURIComponent(`/studio/?sample=${sample.id}`)}`); return; }
    const answers: Draft = { ...EMPTY_DRAFT, ...sample.draft } as Draft;
    patch(answers);
    setExpansion(null);
    startRun(answers, null, sample);
  };

  // /studio/?sample=<id> (from the landing page) starts that sample at once.
  useEffect(() => {
    if (!hydrated || !config) return;
    const id = new URLSearchParams(window.location.search).get('sample');
    const sample = sampleById(id);
    if (!sample) return;
    window.history.replaceState(null, '', '/studio/');
    launchSample(sample);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated, config]);

  // Entering Review: (re)build the structured brief when the answers changed.
  const buildBrief = () => {
    expandAbort.current?.abort();
    const ctrl = new AbortController();
    expandAbort.current = ctrl;
    setExpandingSince(Date.now()); setError(null);
    api.expand({ authors: draft.authors, ...formAnswers(draft) }, ctrl.signal)
      .then((e) => setExpansion({ ...e, key }))
      .catch((e: Error) => { if (e.name !== 'AbortError') setError(e.message); })
      .finally(() => { if (expandAbort.current === ctrl) setExpandingSince(null); });
  };
  useEffect(() => {
    if (!hydrated || step !== 3 || expanding) return;
    if (expansion?.key === key) return;
    buildBrief();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, hydrated, key]);
  // Leaving Review cancels a pending brief.
  useEffect(() => {
    if (step !== 3 && expandAbort.current) { expandAbort.current.abort(); expandAbort.current = null; setExpandingSince(null); }
  }, [step]);

  if (!hydrated) return <div className="min-h-screen" />;

  const progress = Math.min(step, 4) / 4;

  return (
    <div className="relative">
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[520px] overflow-hidden">
        <div className="aurora absolute inset-0 opacity-40" />
      </div>
      <div className="relative mx-auto max-w-[1400px] px-5 pb-24 pt-24 md:px-8">
        <div className="grid gap-10 lg:grid-cols-[260px_1fr]">
          {/* ------------------------------------------------------ rail */}
          <aside className="lg:sticky lg:top-24 lg:h-[calc(100vh-7rem)]">
            <p className="label-mono">New paper</p>
            <h1 className="mt-3 font-display text-[40px] leading-[1] text-white">The <em className="text-gradient pr-1">studio</em></h1>
            <div className="relative mt-8">
              <div aria-hidden className="absolute bottom-5 left-[25px] top-5 w-px bg-white/[0.06]" />
              <motion.div aria-hidden className="absolute left-[25px] top-5 w-px origin-top bg-gradient-to-b from-lavender to-orig"
                style={{ height: 'calc(100% - 2.5rem)' }} animate={{ scaleY: progress }} transition={{ type: 'spring', stiffness: 80, damping: 20 }} />
              <ol className="relative space-y-1">
                {STEPS.map((s, i) => {
                  const active = i === step;
                  const reachable = i < step || (i <= 3 && [0, 1, 2].slice(0, i).every(stepDone)) || (i === 4 && run);
                  return (
                    <li key={s.title}>
                      <button
                        disabled={!reachable || running}
                        onClick={() => setStep(i)}
                        className="focus-ring group relative flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-white/[0.025] disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {active && <motion.span layoutId="rail-active" className="absolute inset-0 rounded-xl border border-lavender/15 bg-white/[0.05]" transition={{ type: 'spring', stiffness: 380, damping: 32 }} />}
                        <span className={`relative grid h-7 w-7 shrink-0 place-items-center rounded-lg border bg-ink-900 font-mono text-[11px] transition-colors duration-300 ${active ? 'border-lavender/60 text-white shadow-[0_0_16px_-4px_rgba(192,183,232,0.7)]' : stepDone(i) ? 'border-orig/30 text-orig' : 'hairline text-lavender/50'}`}>
                          {stepDone(i) && !active ? <Check className="h-3.5 w-3.5" /> : String(i + 1).padStart(2, '0')}
                        </span>
                        <span className="relative">
                          <span className={`block text-[13.5px] ${active ? 'text-white' : 'text-lavender/70'}`}>{s.title}</span>
                          <span className="block text-[11.5px] text-lavender/40">{s.sub}</span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            </div>
            {step <= 2 && (
              <div className="mt-8 space-y-2 border-t hairline pt-6">
                <button onClick={() => launchSample(sampleById('fake-news')!)} className="flex items-center gap-2 text-[12.5px] text-lavender hover:text-white"><Zap className="h-3.5 w-3.5" />Generate a sample paper now</button>
                <button onClick={() => patch(SAMPLE)} className="flex items-center gap-2 text-[12.5px] text-lavender/60 hover:text-white"><Wand2 className="h-3.5 w-3.5" />Fill the form with a sample</button>
                <button onClick={() => { if (confirm('Clear every answer?')) reset(); }} className="flex items-center gap-2 text-[12.5px] text-lavender/40 hover:text-copy"><RotateCcw className="h-3.5 w-3.5" />Start over</button>
                <p className="pt-2 text-[11.5px] text-lavender/35">Answers are saved in this browser as you type.</p>
              </div>
            )}
          </aside>

          {/* ------------------------------------------------------ body */}
          <section className="min-w-0">
            <AnimatePresence mode="wait">
              <motion.div key={step} initial={{ opacity: 0, y: 14, filter: 'blur(6px)' }} animate={{ opacity: 1, y: 0, filter: 'blur(0px)' }} exit={{ opacity: 0, y: -10, filter: 'blur(4px)' }} transition={{ duration: 0.45, ease }}>
                {step === 0 && (
                  <>
                    <QuickStart compact={!!draft.research_topic.trim()} onPick={launchSample} disabled={running} />
                    <StepWork draft={draft} set={set} />
                  </>
                )}
                {step === 1 && <StepMethod draft={draft} set={set} />}
                {step === 2 && <StepFindings draft={draft} set={set} />}
                {step === 3 && (
                  <StepReview
                    since={expandingSince} error={error} expansion={expansion}
                    onField={(k, v) => expansion && setExpansion({ ...expansion, fields: { ...expansion.fields, [k]: v } })}
                    deplagiarize={deplagiarize} setDeplagiarize={setDeplagiarize}
                    format={format} setFormat={setFormat}
                    rewriter={config?.pipeline.rewriter.model}
                    retry={buildBrief}
                    skip={signInNeeded ? undefined : () => startRun(draft, null)}
                  />
                )}
                {step === 4 && run && (
                  <div>
                    <Header
                      index="05"
                      title={run.done ? 'Your paper is ready' : run.error && !run.paperId ? 'Generation stopped' : 'Writing your paper'}
                      sub={(lastRun.current?.answers.research_topic) || draft.research_topic}
                      badge={runSample ? 'Sample paper · illustrative numbers' : undefined}
                    />
                    <RunConsole
                      run={run}
                      topic={lastRun.current?.answers.research_topic || draft.research_topic}
                      rewriter={config?.pipeline.rewriter.model}
                      onOpen={() => run.paperId && router.push(`/paper/?id=${run.paperId}`)}
                      onRetry={lastRun.current ? () => { const r = lastRun.current!; setRun(null); startRun(r.answers, r.expanded, r.sample); } : undefined}
                    />
                  </div>
                )}
                {step === 4 && !run && (
                  <div>
                    <Header index="05" title="Your last run is on the server" sub="Runs keep going when the page closes, and every section is saved as it finishes." />
                    <div className="surface flex flex-wrap items-center justify-between gap-4 rounded-2xl p-6">
                      <p className="max-w-xl text-[14px] text-lavender/60">Open the library to read it, or start a new paper.</p>
                      <div className="flex gap-3">
                        <Button href="/library/" variant="outline"><Library className="h-4 w-4" />Library</Button>
                        <Button onClick={() => setStep(0)}><Plus className="h-4 w-4" />New paper</Button>
                      </div>
                    </div>
                  </div>
                )}
              </motion.div>
            </AnimatePresence>

            {step <= 3 && (
              <div className="mt-10 flex flex-wrap items-center justify-between gap-4 border-t hairline pt-6">
                <Button variant="ghost" onClick={() => setStep(Math.max(0, step - 1))} disabled={step === 0}><ArrowLeft className="h-4 w-4" />Back</Button>
                <div className="flex items-center gap-4">
                  <AnimatePresence>
                    {showMissing && missing.length > 0 && (
                      <motion.p initial={{ opacity: 0, x: 8 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0 }} className="max-w-md text-right text-[12.5px] text-para">
                        Still needed: {missing.join(', ')}
                      </motion.p>
                    )}
                  </AnimatePresence>
                  {step < 3 ? (
                    <Button onClick={next}>Continue<ArrowRight className="h-4 w-4" /></Button>
                  ) : signInNeeded ? (
                    <Button href="/login/?next=/studio/">Sign in to generate</Button>
                  ) : (
                    <Button onClick={generate} disabled={!expansion || expanding} size="lg"><Sparkles className="h-4 w-4" />Generate paper</Button>
                  )}
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

function QuickStart({ compact, onPick, disabled }: { compact: boolean; onPick: (s: Sample) => void; disabled: boolean }) {
  const [open, setOpen] = useState(!compact);
  return (
    <div className="glow-card relative mb-10 overflow-hidden rounded-3xl">
      <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-50" />
      <div className="relative p-6 md:p-7">
        <button type="button" onClick={() => setOpen(!open)} className="flex w-full flex-wrap items-center justify-between gap-4 text-left">
          <span>
            <span className="label-mono flex items-center gap-2 !text-lavender"><Zap className="h-3.5 w-3.5" />Just want to see it work?</span>
            <span className="mt-2 block font-display text-[clamp(24px,2.6vw,32px)] leading-tight text-white">Generate a sample paper in one click.</span>
            <span className="mt-1.5 block text-[13.5px] text-lavender/55">Pick a topic and watch both models write, cite and de-plagiarize it. No questions. Sample numbers are illustrative.</span>
          </span>
          <ChevronDown className={`h-5 w-5 text-lavender/60 transition-transform duration-500 ${open ? 'rotate-180' : ''}`} />
        </button>
        <AnimatePresence initial={false}>
          {open && (
            <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.5, ease }} className="overflow-hidden">
              <SampleCards className="pt-6" onPick={onPick} disabled={disabled} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

function Header({ index, title, sub, badge }: { index: string; title: string; sub?: string; badge?: string }) {
  return (
    <div className="mb-10">
      <p className="flex items-center gap-3 font-mono text-[12px] text-violet">
        {index}
        {badge && <span className="rounded-full border border-para/25 bg-para/[0.06] px-2.5 py-0.5 text-[10.5px] uppercase tracking-wider text-para">{badge}</span>}
      </p>
      <h2 className="mt-2 font-display text-[clamp(34px,4vw,52px)] leading-[1.02] text-white">{title}</h2>
      {sub && <p className="mt-3 max-w-2xl text-[15px] text-lavender/55">{sub}</p>}
    </div>
  );
}

type SetFn = <K extends keyof Draft>(k: K, v: Draft[K]) => void;

function Block({ children }: { children: React.ReactNode }) {
  return <div className="surface rounded-2xl p-6 md:p-7">{children}</div>;
}

function StepWork({ draft, set }: { draft: Draft; set: SetFn }) {
  const suggestion = suggestDomain(draft.research_topic);
  const authors = draft.authors.length ? draft.authors : [{ name: '', email: '', department: '', institution: '' }];
  const setAuthor = (i: number, k: keyof Draft['authors'][number], v: string) =>
    set('authors', authors.map((a, j) => (j === i ? { ...a, [k]: v } : a)));
  return (
    <div className="space-y-5">
      <Header index="01" title="What is the paper about?" sub="Plain language is fine. Model I turns these answers into a structured brief you can review before anything is written." />
      <Block>
        <Label htmlFor="topic" required hint={<Counter value={draft.research_topic} soft={30} />}>Research topic</Label>
        <Input id="topic" value={draft.research_topic} onChange={(e) => set('research_topic', e.target.value)} placeholder="e.g. Detecting phishing emails with a lightweight transformer" />
        <div className="mt-5">
          <Label htmlFor="domain" required>Domain</Label>
          <div className="flex flex-wrap items-center gap-3">
            <Input id="domain" className="max-w-md" value={draft.domain} onChange={(e) => set('domain', e.target.value)} placeholder="e.g. Natural Language Processing" />
            {suggestion && suggestion !== draft.domain && (
              <button onClick={() => set('domain', suggestion)} className="rounded-lg border border-dashed border-lavender/30 px-3 py-1.5 text-[12.5px] text-lavender hover:bg-lavender/5">Use “{suggestion}”</button>
            )}
          </div>
        </div>
      </Block>
      <Block>
        <Label required>Type of work</Label>
        <Choice name="research_type" options={RESEARCH_TYPES} value={draft.research_type} onChange={(v) => set('research_type', v)} />
        <div className="mt-6"><Label required>How complete is it?</Label>
          <Choice name="completion" options={COMPLETION} value={draft.completion_status} onChange={(v) => set('completion_status', v)} /></div>
      </Block>
      <Block>
        <Label htmlFor="problem" required hint={<Counter value={draft.problem_statement} />}>Problem</Label>
        <Textarea id="problem" value={draft.problem_statement} onChange={(e) => set('problem_statement', e.target.value)} placeholder="What real-world problem exists, why does it matter, and what do current solutions fail to do?" />
        <div className="mt-5">
          <Label htmlFor="contrib" required hint={<Counter value={draft.contribution} />}>Main contribution</Label>
          <Textarea id="contrib" minRows={2} value={draft.contribution} onChange={(e) => set('contribution', e.target.value)} placeholder="The one thing this work adds. Include your headline number if you have one." />
        </div>
      </Block>
      <Block>
        <div className="mb-4 flex items-center justify-between">
          <Label>Authors</Label>
          <button onClick={() => set('authors', [...authors, { name: '', email: '', department: '', institution: '' }])} className="flex items-center gap-1.5 text-[12.5px] text-lavender/70 hover:text-white"><Plus className="h-3.5 w-3.5" />Add author</button>
        </div>
        <div className="space-y-3">
          {authors.map((a, i) => (
            <div key={i} className="grid gap-2 sm:grid-cols-[1fr_1fr_1fr_1fr_auto]">
              <Input aria-label="Name" placeholder="Full name" value={a.name} onChange={(e) => setAuthor(i, 'name', e.target.value)} />
              <Input aria-label="Email" placeholder="Email" value={a.email} onChange={(e) => setAuthor(i, 'email', e.target.value)} />
              <Input aria-label="Department" placeholder="Department" value={a.department} onChange={(e) => setAuthor(i, 'department', e.target.value)} />
              <Input aria-label="Institution" placeholder="Institution" value={a.institution} onChange={(e) => setAuthor(i, 'institution', e.target.value)} />
              <button aria-label="Remove author" disabled={authors.length === 1} onClick={() => set('authors', authors.filter((_, j) => j !== i))} className="grid h-11 w-11 place-items-center rounded-xl text-lavender/40 hover:bg-copy/10 hover:text-copy disabled:opacity-20"><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}
        </div>
      </Block>
    </div>
  );
}

function StepMethod({ draft, set }: { draft: Draft; set: SetFn }) {
  const [adv, setAdv] = useState(Boolean(draft.formal_problem_def || draft.ethical_considerations || draft.special_requirements));
  return (
    <div className="space-y-5">
      <Header index="02" title="How did you do it?" sub="Keep the three labels in the approach box; each part feeds a different section." />
      <Block>
        <Label htmlFor="approach" required hint={<Counter value={draft.approach} />}>Approach</Label>
        <Textarea id="approach" minRows={9} value={draft.approach} onChange={(e) => set('approach', e.target.value)} />
      </Block>
      <Block>
        <Label htmlFor="data" required hint={<Counter value={draft.data_and_tools} />}>Data and tools</Label>
        <Textarea id="data" value={draft.data_and_tools} onChange={(e) => set('data_and_tools', e.target.value)} placeholder="Dataset, size, split; languages, frameworks and hardware." />
        <div className="mt-5">
          <Label htmlFor="baselines" required hint={<Counter value={draft.baselines} />}>Baselines and related work</Label>
          <Textarea id="baselines" value={draft.baselines} onChange={(e) => set('baselines', e.target.value)} placeholder="What you compared against, and what earlier work misses." />
        </div>
      </Block>
      <div className="surface rounded-2xl">
        <button onClick={() => setAdv(!adv)} className="flex w-full items-center justify-between px-6 py-5 text-left md:px-7">
          <span><span className="text-[14px] font-medium text-white">Advanced</span><span className="ml-3 text-[12.5px] text-lavender/45">formal definition, ethics, special requirements</span></span>
          <ChevronDown className={`h-4 w-4 text-lavender/60 transition-transform ${adv ? 'rotate-180' : ''}`} />
        </button>
        <AnimatePresence initial={false}>
          {adv && (
            <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.4, ease }} className="overflow-hidden">
              <div className="space-y-5 px-6 pb-6 md:px-7">
                <div><Label htmlFor="formal">Formal problem definition</Label><Textarea id="formal" minRows={2} value={draft.formal_problem_def} onChange={(e) => set('formal_problem_def', e.target.value)} placeholder="Inputs, outputs, objective. LaTeX math like $f(x)$ is kept." /></div>
                <div><Label htmlFor="ethics">Ethical considerations</Label><Textarea id="ethics" minRows={2} value={draft.ethical_considerations} onChange={(e) => set('ethical_considerations', e.target.value)} /></div>
                <div><Label htmlFor="special">Special requirements</Label><Textarea id="special" minRows={2} value={draft.special_requirements} onChange={(e) => set('special_requirements', e.target.value)} placeholder="e.g. keep the abstract under 200 words" /></div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

function StepFindings({ draft, set }: { draft: Draft; set: SetFn }) {
  const hypo = isHypothetical(draft);
  return (
    <div className="space-y-5">
      <Header index="03" title={hypo ? 'What do you expect to find?' : 'What did you find?'} sub={hypo ? 'These will be written as anticipated outcomes, never as achieved results.' : 'Numbers are copied as given and are never changed by either model.'} />
      <Block>
        <Label htmlFor="results" required hint={<Counter value={draft.results} />}>{hypo ? 'Expected outcomes' : 'Results'}</Label>
        <Textarea id="results" value={draft.results} onChange={(e) => set('results', e.target.value)} placeholder={hypo ? 'What you expect to measure and why.' : 'e.g. Accuracy 94.2% vs 87.3% for BERT-base; 45 ms per article.'} />
        <div className="mt-5">
          <Label htmlFor="interp" required hint={<Counter value={draft.interpretation} />}>Interpretation</Label>
          <Textarea id="interp" value={draft.interpretation} onChange={(e) => set('interpretation', e.target.value)} placeholder="What the results mean and why your method behaves this way." />
        </div>
      </Block>
      <Block>
        <Label htmlFor="limits" required hint={<Counter value={draft.limitations_and_future} />}>Limitations and future work</Label>
        <Textarea id="limits" value={draft.limitations_and_future} onChange={(e) => set('limitations_and_future', e.target.value)} placeholder="Where it falls short, and what comes next." />
      </Block>
    </div>
  );
}

const BRIEF_STEPS = [
  'Reading your problem statement',
  'Splitting the approach into method fields',
  'Copying every number exactly as you gave it',
  'Checking nothing was added that you did not write',
  'Filling the related-work and results fields',
];

function StepReview({ since, error, expansion, onField, deplagiarize, setDeplagiarize, format, setFormat, rewriter, retry, skip }: {
  since: number | null; error: string | null; expansion: ReturnType<typeof useDraft.getState>['expansion'];
  onField: (k: ExpandedKey, v: string) => void; deplagiarize: boolean; setDeplagiarize: (v: boolean) => void;
  format: FormattingMode; setFormat: (f: FormattingMode) => void; rewriter?: string;
  retry: () => void; skip?: () => void;
}) {
  const loading = since !== null;
  const seconds = useSeconds(since);
  const slow = seconds >= 20;
  return (
    <div className="space-y-5">
      <Header index="04" title="Review the brief" sub="This is exactly what each section prompt will see. Edit anything; nothing is written until you press Generate." />

      <div className="surface flex flex-wrap items-center justify-between gap-4 rounded-2xl p-6">
        <div className="max-w-xl">
          <p className="text-[14.5px] font-medium text-white">Run Model II automatically</p>
          <p className="mt-1 text-[13px] leading-relaxed text-lavender/55">After drafting, detect sentences that sit too close to a source and rewrite them{rewriter ? <> with <span className="font-mono text-[12px] text-lavender">{rewriter}</span></> : ''}. You can also run it later from the paper.</p>
        </div>
        <Toggle checked={deplagiarize} onChange={setDeplagiarize} label="Run Model II automatically" />
      </div>

      <div className="surface rounded-2xl p-6">
        <p className="text-[14.5px] font-medium text-white">Paper format</p>
        <p className="mt-1 text-[13px] leading-relaxed text-lavender/55">Sets the layout, fonts, numbering and reference style of the PDF and LaTeX. Model III&apos;s flowcharts and tables are placed for this format. You can switch later from the paper.</p>
        <div className="mt-4 grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Paper format">
          {FORMATS.map((f) => (
            <button key={f.id} role="radio" aria-checked={format === f.id} onClick={() => setFormat(f.id)}
              className={`focus-ring rounded-xl border px-4 py-3 text-left transition-colors ${format === f.id ? 'border-lavender/50 bg-lavender/[0.07]' : 'hairline hover:border-[var(--line-strong)]'}`}>
              <span className="flex items-center gap-2 text-[13.5px] text-white">
                <span className={`grid h-3.5 w-3.5 place-items-center rounded-full border ${format === f.id ? 'border-lavender' : 'border-lavender/30'}`}>
                  {format === f.id && <span className="h-1.5 w-1.5 rounded-full bg-lavender" />}
                </span>
                {f.label}
              </span>
              <span className="mt-0.5 block pl-5.5 text-[11.5px] text-lavender/45">{f.sub}</span>
            </button>
          ))}
        </div>
      </div>

      {loading && (
        <div className="glow-card relative overflow-hidden rounded-2xl p-7">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <AnimatePresence mode="wait">
              <motion.p key={Math.floor(seconds / 3) % BRIEF_STEPS.length} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.35 }} className="shimmer-text text-[15px] font-medium">
                Model I · {BRIEF_STEPS[Math.floor(seconds / 3) % BRIEF_STEPS.length]}…
              </motion.p>
            </AnimatePresence>
            <span className="flex items-center gap-1.5 font-mono text-[12px] text-lavender/50"><Clock className="h-3.5 w-3.5" />{seconds}s</span>
          </div>
          <div className="mt-6 space-y-3">
            {[80, 95, 60, 88, 72].map((w, i) => (
              <div key={i} className="relative h-3 overflow-hidden rounded bg-white/[0.04]" style={{ width: `${w}%` }}>
                <span className="sweep absolute inset-0" style={{ animationDelay: `${i * 0.15}s` }} />
              </div>
            ))}
          </div>
          <AnimatePresence>
            {slow && (
              <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }} className="overflow-hidden">
                <div className="mt-6 flex flex-wrap items-center justify-between gap-4 border-t hairline pt-5">
                  <p className="max-w-lg text-[13px] text-lavender/60">The model is slower than usual. Kraper switches to a direct mapping of your answers after about 50 s, or you can skip this step: the brief is then built during generation.</p>
                  {skip && <Button variant="outline" onClick={skip}><Zap className="h-4 w-4" />Skip review and generate</Button>}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      )}
      {error && !loading && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-copy/30 bg-copy/5 p-6">
          <p className="text-[14px] text-copy">{error}</p>
          <div className="flex gap-3">
            <Button variant="outline" onClick={retry}><RotateCcw className="h-4 w-4" />Try again</Button>
            {skip && <Button onClick={skip}><Zap className="h-4 w-4" />Generate anyway</Button>}
          </div>
        </div>
      )}
      {expansion && !loading && (
        <>
          {expansion.degraded && (
            <div className="rounded-2xl border border-para/25 bg-para/[0.04] p-5 text-[13px] text-lavender-soft/80">
              <p className="font-medium text-para">Model I did not answer in time, so your answers were mapped to the brief directly.</p>
              <p className="mt-1 text-lavender/60">Nothing was invented and nothing was dropped. You can edit the fields, generate as is, or <button onClick={retry} className="underline hover:text-white">ask the model again</button>.</p>
            </div>
          )}
          {expansion.removed.length > 0 && (
            <div className="rounded-2xl border border-para/25 bg-para/[0.04] p-5 text-[13px] text-lavender-soft/80">
              <p className="font-medium text-para">{expansion.removed.length} sentence{expansion.removed.length === 1 ? ' was' : 's were'} dropped because they added details you never gave:</p>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-lavender/60">{expansion.removed.slice(0, 4).map((r, i) => <li key={i}>{r.sentence}</li>)}</ul>
            </div>
          )}
          {EXPANDED_GROUPS.map((g, gi) => (
            <motion.div key={g.title} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: gi * 0.06, duration: 0.5, ease }}>
              <Block>
                <p className="label-mono mb-5">{g.title}</p>
                <div className="grid gap-5 md:grid-cols-2">
                  {g.fields.map(([k, label]) => (
                    <div key={k}>
                      <Label htmlFor={k}>{label}</Label>
                      <Textarea id={k} minRows={2} value={expansion.fields[k] ?? ''} onChange={(e) => onField(k, e.target.value)} placeholder="Left empty: the paper will not mention it." />
                    </div>
                  ))}
                </div>
              </Block>
            </motion.div>
          ))}
        </>
      )}
    </div>
  );
}
