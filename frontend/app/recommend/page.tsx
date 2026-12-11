'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useState } from 'react';
import { ArrowUpRight, Check, Compass, Lightbulb, Loader2, TrendingDown, TrendingUp, TriangleAlert } from 'lucide-react';
import Button from '@/components/ui/Button';
import Reveal from '@/components/fx/Reveal';
import SkeletonCards from '@/components/fx/Skeleton';
import { Counter, Input, Label, Textarea } from '@/components/ui/Field';
import { api } from '@/lib/api';
import { useEngine, needsSignIn } from '@/lib/engine';
import type { IdeaCheck } from '@/lib/types';

const EXAMPLE = {
  title: 'Acoustic monitoring of beehive health with low-power edge sensors',
  domain: 'internet of things',
  description: 'A solar-powered microphone node records the sound inside a hive. A small on-device model flags swarming and queen loss from the audio, and the beekeeper gets an alert over LoRa. We will collect recordings from local apiaries and compare against threshold-based detectors.',
};

const VERDICT_TONE: Record<IdeaCheck['verdict'], { ring: string; text: string }> = {
  worth_doing: { ring: 'var(--color-orig)', text: 'text-orig' },
  refine: { ring: 'var(--color-para)', text: 'text-para' },
  reconsider: { ring: 'var(--color-copy)', text: 'text-copy' },
};

const SCORE_ROWS: { key: keyof IdeaCheck['scores']; label: string; hint: string }[] = [
  { key: 'novelty', label: 'Novelty', hint: 'measured: distance from the closest existing work' },
  { key: 'impact', label: 'Impact', hint: 'would a good result matter?' },
  { key: 'feasibility', label: 'Feasibility', hint: 'data, compute and time for a student team' },
  { key: 'clarity', label: 'Clarity', hint: 'is the problem and approach well defined?' },
  { key: 'activity', label: 'Topic activity', hint: 'measured: papers per year and growth' },
];

function OverallRing({ value, verdict }: { value: number; verdict: IdeaCheck['verdict'] }) {
  const size = 150, stroke = 9, r = (size - stroke) / 2, c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(10, value));
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} stroke="rgba(192,183,232,0.08)" strokeWidth={stroke} fill="none" />
        <motion.circle cx={size / 2} cy={size / 2} r={r} stroke={VERDICT_TONE[verdict].ring} strokeWidth={stroke} fill="none"
          strokeLinecap="round" strokeDasharray={c} initial={{ strokeDashoffset: c }}
          animate={{ strokeDashoffset: c - (v / 10) * c }} transition={{ duration: 1.4, ease: [0.16, 1, 0.3, 1] }} />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="font-display text-[44px] leading-none text-white">{v.toFixed(1)}</span>
        <span className="label-mono mt-1 !text-[10px]">out of 10</span>
      </div>
    </div>
  );
}

function ScoreBar({ label, hint, value, i }: { label: string; hint: string; value: number | null | undefined; i: number }) {
  const known = typeof value === 'number';
  return (
    <div className="grid grid-cols-[120px_1fr_44px] items-center gap-4" title={hint}>
      <div>
        <p className="text-[13px] text-white">{label}</p>
        <p className="text-[11px] leading-tight text-lavender/40">{hint}</p>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-white/[0.05]">
        {known && (
          <motion.div className="h-full rounded-full bg-gradient-to-r from-violet/70 to-lavender"
            initial={{ width: 0 }} animate={{ width: `${(value! / 10) * 100}%` }}
            transition={{ delay: 0.15 + i * 0.07, duration: 0.9, ease: [0.16, 1, 0.3, 1] }} />
        )}
      </div>
      <p className="text-right font-mono text-[13px] text-lavender/80">{known ? value!.toFixed(1) : '—'}</p>
    </div>
  );
}

function ActivityBars({ a }: { a: NonNullable<IdeaCheck['activity']> }) {
  const max = Math.max(1, ...a.series.map((s) => s.works));
  const up = (a.growth ?? 0) >= 0;
  return (
    <div>
      <div className="flex h-24 items-end gap-2">
        {a.series.map((s, i) => (
          <div key={s.year} className="flex flex-1 flex-col items-center gap-1.5">
            <motion.div className="w-full rounded-t-md bg-lavender/25" initial={{ height: 0 }}
              animate={{ height: `${Math.max(3, (s.works / max) * 80)}px` }} transition={{ delay: i * 0.06, duration: 0.7 }}
              title={`${s.works.toLocaleString()} papers in ${s.year}`} />
            <span className="font-mono text-[10px] text-lavender/40">{String(s.year).slice(2)}</span>
          </div>
        ))}
      </div>
      <p className="mt-3 flex items-center gap-1.5 text-[12.5px] text-lavender/60">
        {up ? <TrendingUp className="h-3.5 w-3.5 text-orig" /> : <TrendingDown className="h-3.5 w-3.5 text-para" />}
        {a.total.toLocaleString()} papers in {a.series.length} years
        {a.growth !== null && <> · {up ? '+' : ''}{Math.round(a.growth * 100)}% in the last two years</>}
      </p>
    </div>
  );
}

const EASE = [0.16, 1, 0.3, 1] as const;

function List({ icon, title, items, tone }: { icon: React.ReactNode; title: string; items: string[]; tone: string }) {
  if (!items.length) return null;
  return (
    <div className="surface rounded-2xl p-5">
      <p className={`flex items-center gap-2 text-[13px] font-medium ${tone}`}>{icon}{title}</p>
      <ul className="mt-3 space-y-2">
        {items.map((t, i) => (
          <motion.li key={t} initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: 0 }}
            transition={{ delay: 0.35 + i * 0.06, duration: 0.4, ease: EASE }} className="text-[13px] leading-relaxed text-lavender/70">{t}</motion.li>
        ))}
      </ul>
    </div>
  );
}

function Result({ r }: { r: IdeaCheck }) {
  const tone = VERDICT_TONE[r.verdict];
  const sim = r.novelty.closest_similarity;
  return (
    <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.5 }} className="space-y-4">
      <div className="surface grid gap-8 rounded-3xl p-7 md:grid-cols-[auto_1fr] md:p-9">
        <div className="flex flex-col items-center gap-3">
          <OverallRing value={r.overall} verdict={r.verdict} />
          <p className={`text-center font-display text-[22px] leading-tight ${tone.text}`}>{r.verdict_label}</p>
        </div>
        <div className="min-w-0 space-y-4">
          <p className="label-mono">How it scores</p>
          {SCORE_ROWS.map((row, i) => <ScoreBar key={row.key} label={row.label} hint={row.hint} value={r.scores[row.key]} i={i} />)}
          {r.assessment?.summary && <p className="border-t hairline pt-4 text-[14px] leading-relaxed text-lavender/75">{r.assessment.summary}</p>}
          {r.notes.map((n) => <p key={n} className="text-[12px] text-para">{n}</p>)}
        </div>
      </div>

      <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15, duration: 0.55, ease: EASE }}
        className="grid gap-4 md:grid-cols-[1.4fr_1fr]">
        <div className="surface rounded-2xl p-6">
          <p className="label-mono">Does similar work exist?</p>
          <p className="mt-2 font-display text-[24px] leading-tight text-white">{r.novelty.label}</p>
          <p className="mt-1 text-[12.5px] text-lavender/50">
            {sim !== null ? <>Closest match {Math.round(sim * 100)}% similar · </> : null}
            {r.novelty.close_matches} close match{r.novelty.close_matches === 1 ? '' : 'es'} among {r.novelty.candidates_checked} papers checked
          </p>
          <div className="mt-5 space-y-2.5">
            {r.similar.map((w, i) => (
              <motion.a key={w.title} href={w.url ?? undefined} target="_blank" rel="noreferrer"
                initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.25 + Math.min(i, 8) * 0.05, duration: 0.45, ease: EASE }}
                whileHover={{ x: 3 }}
                className="group flex items-start gap-3 rounded-xl border hairline px-4 py-3 transition-colors hover:border-lavender/30 hover:bg-white/[0.02]">
                <span className={`mt-0.5 shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[11px] ${(w.similarity ?? 0) >= 0.82 ? 'bg-copy/10 text-copy' : (w.similarity ?? 0) >= 0.7 ? 'bg-para/10 text-para' : 'bg-lavender/10 text-lavender'}`}>
                  {w.similarity !== null ? `${Math.round(w.similarity * 100)}%` : '—'}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13.5px] leading-snug text-white group-hover:underline">{w.title}</span>
                  <span className="mt-0.5 block truncate text-[11.5px] text-lavender/45">
                    {[w.year, w.venue, w.cited_by != null ? `${w.cited_by} citations` : null].filter(Boolean).join(' · ')}
                  </span>
                </span>
                {w.url && <ArrowUpRight className="h-4 w-4 shrink-0 text-lavender/40 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-white" />}
              </motion.a>
            ))}
            {!r.similar.length && <p className="text-[13px] text-lavender/45">The literature search returned nothing for this idea.</p>}
          </div>
        </div>
        <div className="space-y-4">
          {r.activity && (
            <div className="surface rounded-2xl p-6">
              <p className="label-mono mb-4">Papers on this topic per year</p>
              <ActivityBars a={r.activity} />
            </div>
          )}
          <List icon={<Check className="h-4 w-4" />} title="Strengths" items={r.assessment?.strengths ?? []} tone="text-orig" />
          <List icon={<TriangleAlert className="h-4 w-4" />} title="Risks" items={r.assessment?.risks ?? []} tone="text-para" />
          <List icon={<Compass className="h-4 w-4" />} title="How to stand apart" items={r.assessment?.differentiate ?? []} tone="text-lavender" />
        </div>
      </motion.div>
      <p className="text-[11.5px] text-lavender/35">Novelty and topic activity are measured from OpenAlex/Crossref papers; impact, feasibility and clarity are the model&apos;s judgement given those papers.</p>
    </motion.div>
  );
}

export default function RecommendPage() {
  const { status, config, userEmail } = useEngine();
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState('');
  const [description, setDescription] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<IdeaCheck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const signIn = needsSignIn(config, userEmail);
  const words = description.trim() ? description.trim().split(/\s+/).length : 0;
  const ready = title.trim().length >= 4 && words >= 8;

  const run = async () => {
    if (!ready) return;
    setLoading(true); setError(null);
    try { setResult(await api.ideaCheck({ title: title.trim(), description: description.trim(), domain: domain.trim() })); }
    catch (e) { setError((e as Error).message); setResult(null); }
    finally { setLoading(false); }
  };

  return (
    <div className="mx-auto min-h-screen max-w-[1100px] px-5 pb-24 pt-32 md:px-8">
      <Reveal>
        <p className="label-mono">Recommender</p>
        <h1 className="mt-3 font-display text-[clamp(44px,5.5vw,76px)] leading-[0.95] text-white">Is it worth doing?</h1>
        <p className="mt-4 max-w-xl text-[14.5px] text-lavender/55">Describe your project idea. Kraper searches the published literature for similar work, measures how close it is and how active the topic is, and tells you whether the idea is worth pursuing and how to make it stand out.</p>
      </Reveal>

      <form onSubmit={(e) => { e.preventDefault(); run(); }} className="surface mt-10 space-y-5 rounded-3xl p-6 md:p-8">
        <div className="grid gap-5 md:grid-cols-[1.6fr_1fr]">
          <div>
            <Label htmlFor="idea-title" required>Project title</Label>
            <Input id="idea-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Detecting fake news with a hybrid CNN-LSTM model" maxLength={300} />
          </div>
          <div>
            <Label htmlFor="idea-domain" hint="optional">Domain</Label>
            <Input id="idea-domain" value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="e.g. natural language processing" maxLength={120} />
          </div>
        </div>
        <div>
          <Label htmlFor="idea-desc" required hint={<Counter value={description} soft={300} />}>Description</Label>
          <Textarea id="idea-desc" value={description} onChange={(e) => setDescription(e.target.value)} minRows={4}
            placeholder="What problem does it solve, how will you approach it, and what data will you use? A few sentences is enough." />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="lg" loading={loading} disabled={signIn || status !== 'online' || !ready} icon={<Lightbulb className="h-4 w-4" />}>Check my idea</Button>
          <button type="button" onClick={() => { setTitle(EXAMPLE.title); setDomain(EXAMPLE.domain); setDescription(EXAMPLE.description); }}
            className="text-[12.5px] text-lavender/50 hover:text-white">Try an example</button>
          {!ready && (title || description) && <span className="text-[12px] text-lavender/40">A title and at least 8 words of description</span>}
        </div>
        {signIn && <p className="text-[13px] text-para">Sign in to check an idea.</p>}
      </form>

      <div className="mt-10">
        {error && <p className="rounded-xl border border-copy/25 bg-copy/5 px-4 py-3 text-[13px] text-copy">{error}</p>}
        {loading && (
          <>
            <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/50"><Loader2 className="h-3.5 w-3.5 animate-spin" />searching the literature and weighing the idea…</p>
            <SkeletonCards count={1} lines={4} height={230} className="mt-5" />
            <SkeletonCards count={2} lines={3} height={190} className="mt-4 grid gap-4 md:grid-cols-[1.4fr_1fr]" />
          </>
        )}
        <AnimatePresence mode="wait">{result && !loading && <Result key={result.title + result.overall} r={result} />}</AnimatePresence>
      </div>
    </div>
  );
}
