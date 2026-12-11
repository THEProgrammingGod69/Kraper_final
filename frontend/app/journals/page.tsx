'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useState } from 'react';
import { ArrowUpRight, BookOpen, CalendarClock, Loader2, RefreshCw, Search, Unlock } from 'lucide-react';
import Button from '@/components/ui/Button';
import Reveal from '@/components/fx/Reveal';
import SkeletonCards from '@/components/fx/Skeleton';
import { api, wikicfpLink } from '@/lib/api';
import { useDraft } from '@/lib/draft';
import { useEngine, needsSignIn } from '@/lib/engine';
import type { Journal, JournalCall, JournalResult } from '@/lib/types';

const SUGGESTED = ['computer vision', 'natural language processing', 'machine learning', 'robotics', 'cybersecurity', 'internet of things', 'signal processing', 'software engineering'];

const SOURCE_LABEL: Record<string, string> = { openalex: 'OpenAlex', doaj: 'DOAJ', mdpi: 'MDPI', wikicfp: 'WikiCFP' };

function daysUntil(iso: string | null) {
  if (!iso) return null;
  return Math.ceil((new Date(iso).getTime() - Date.now()) / 86400000);
}

function JournalCard({ j, i }: { j: Journal; i: number }) {
  return (
    <motion.article initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.03, 0.5), duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
      whileHover={{ y: -3, transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] } }}
      className="surface group grid gap-5 rounded-2xl p-6 transition-[border-color,box-shadow] duration-300 hover:border-lavender/20 hover:shadow-[0_24px_60px_-30px_rgba(129,118,175,0.55)] md:grid-cols-[1fr_auto]">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          {j.open_access && <span className="flex items-center gap-1 rounded-md bg-orig/10 px-2 py-0.5 font-mono text-[10.5px] text-orig"><Unlock className="h-3 w-3" />open access</span>}
          {j.issn.slice(0, 2).map((s) => <span key={s} className="font-mono text-[10.5px] text-lavender/40">ISSN {s}</span>)}
        </div>
        <h3 className="mt-3 font-display text-[22px] leading-tight text-white">
          {j.link ? <a href={j.link} target="_blank" rel="noreferrer" className="hover:underline">{j.name}</a> : j.name}
        </h3>
        {j.publisher && <p className="mt-1 text-[13px] text-lavender/55">{j.publisher}</p>}
        {j.subjects.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {j.subjects.slice(0, 5).map((s) => <span key={s} className="rounded-full border hairline px-2 py-0.5 text-[11px] text-lavender/50">{s}</span>)}
          </div>
        )}
        <p className="mt-3 font-mono text-[10.5px] text-lavender/35">from {Object.keys(j.sources).map((k) => SOURCE_LABEL[k] ?? k).join(' + ')}</p>
      </div>
      <div className="flex flex-row items-end justify-between gap-4 md:flex-col md:items-end">
        <div className="grid grid-cols-3 gap-5 text-right md:grid-cols-1 md:gap-2">
          <div><p className="font-mono text-[10px] uppercase text-lavender/40">h-index</p><p className="font-display text-[26px] leading-none text-white">{j.h_index ?? '—'}</p></div>
          {j.mean_citedness_2y != null && <div title="OpenAlex 2-year mean citedness (similar in spirit to an impact factor, not the official one)"><p className="font-mono text-[10px] uppercase text-lavender/40">2-yr citedness</p><p className="text-[14px] text-lavender/80">{j.mean_citedness_2y}</p></div>}
          {j.apc_usd != null && <div><p className="font-mono text-[10px] uppercase text-lavender/40">APC</p><p className="text-[14px] text-lavender/80">{j.apc_usd === 0 ? 'free' : `$${j.apc_usd.toLocaleString()}`}</p></div>}
        </div>
        {j.link && (
          <a href={j.link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 rounded-lg border hairline px-3 py-1.5 text-[12.5px] text-lavender/80 transition-colors hover:border-lavender/40 hover:text-white">
            Visit journal <ArrowUpRight className="h-3.5 w-3.5" />
          </a>
        )}
      </div>
    </motion.article>
  );
}

function CallRow({ c }: { c: JournalCall }) {
  const left = daysUntil(c.submission_deadline);
  return (
    <a href={c.website || wikicfpLink(c.wikicfp_id)} target="_blank" rel="noreferrer"
      className="group flex items-center gap-4 rounded-xl border hairline px-4 py-3 transition-colors hover:border-lavender/30 hover:bg-white/[0.02]">
      <CalendarClock className="h-4 w-4 shrink-0 text-lavender/40" />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13.5px] text-white group-hover:underline">{c.name}</span>
        <span className="block text-[11.5px] text-lavender/45">{c.deadline_text ? `deadline ${c.deadline_text}` : 'deadline not announced'}</span>
      </span>
      {left !== null && left >= 0 && <span className={`font-mono text-[12px] ${left <= 21 ? 'text-para' : 'text-lavender/60'}`}>{left} days</span>}
      <ArrowUpRight className="h-4 w-4 shrink-0 text-lavender/40 group-hover:text-white" />
    </a>
  );
}

export default function JournalsPage() {
  const { status, config, userEmail } = useEngine();
  const draftDomain = useDraft((s) => s.draft.domain);
  const [domain, setDomain] = useState(draftDomain || '');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<(JournalResult & { q: string }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const signIn = needsSignIn(config, userEmail);

  const search = async (q = domain, refresh = false) => {
    if (!q.trim()) return;
    setDomain(q); setLoading(true); setError(null);
    try { setResult({ ...(await api.journals(q.trim(), refresh)), q }); }
    catch (e) { setError((e as Error).message); setResult(null); }
    finally { setLoading(false); }
  };

  return (
    <div className="mx-auto min-h-screen max-w-[1100px] px-5 pb-24 pt-32 md:px-8">
      <Reveal>
        <p className="label-mono">Journal finder</p>
        <h1 className="mt-3 font-display text-[clamp(44px,5.5vw,76px)] leading-[0.95] text-white">Which journal fits.</h1>
        <p className="mt-4 max-w-lg text-[14.5px] text-lavender/55">Journals for your field from OpenAlex, DOAJ and the MDPI directory, plus open journal calls for papers from WikiCFP. Every journal links straight to its own site.</p>
      </Reveal>

      <form onSubmit={(e) => { e.preventDefault(); search(); }} className="mt-10 flex flex-col gap-3 sm:flex-row">
        <label className="flex h-12 flex-1 items-center gap-3 rounded-2xl border hairline bg-ink-850/60 px-4 focus-within:border-lavender/40 focus-within:ring-4 focus-within:ring-lavender/10">
          <Search className="h-4 w-4 text-lavender/40" />
          <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="e.g. computer vision" className="flex-1 bg-transparent text-[15px] text-white outline-none placeholder:text-lavender/35" />
        </label>
        <Button size="lg" type="submit" loading={loading} disabled={signIn || status !== 'online' || !domain.trim()} icon={<BookOpen className="h-4 w-4" />}>Find journals</Button>
      </form>
      <div className="mt-4 flex flex-wrap gap-2">
        {SUGGESTED.map((s) => (
          <button key={s} onClick={() => search(s)} disabled={loading || signIn} className="rounded-full border hairline px-3 py-1 text-[12px] text-lavender/55 transition-colors hover:border-lavender/30 hover:text-white disabled:opacity-40">{s}</button>
        ))}
      </div>
      {signIn && <p className="mt-6 text-[13px] text-para">Sign in to search journals.</p>}

      <div className="mt-12">
        {error && <p className="rounded-xl border border-copy/25 bg-copy/5 px-4 py-3 text-[13px] text-copy">{error}</p>}
        {loading && !result && (
          <>
            <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/50"><Loader2 className="h-3.5 w-3.5 animate-spin" />searching journal directories…</p>
            <SkeletonCards count={3} className="mt-6 space-y-4" />
          </>
        )}
        <AnimatePresence mode="wait">
          {result && (
            <motion.div key={result.q} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="space-y-10">
              {result.calls.length > 0 && (
                <section>
                  <p className="label-mono mb-3">Open calls for papers</p>
                  <div className="space-y-2">{result.calls.map((c) => <CallRow key={c.wikicfp_id} c={c} />)}</div>
                </section>
              )}
              <section>
                <div className="mb-5 flex items-center justify-between">
                  <p className="text-[13px] text-lavender/55"><span className="text-white">{result.journals.length}</span> journal{result.journals.length === 1 ? '' : 's'} for &ldquo;{result.q}&rdquo; <span className="ml-2 font-mono text-[10.5px] text-lavender/35">{result.status}{result.cached ? ' · cached' : ''}</span></p>
                  <button onClick={() => search(result.q, true)} disabled={loading} className="flex items-center gap-1.5 text-[12px] text-lavender/50 hover:text-white disabled:opacity-40"><RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />Refresh</button>
                </div>
                <div className="space-y-3">{result.journals.map((j, i) => <JournalCard key={j.name + i} j={j} i={i} />)}</div>
                {result.journals.length === 0 && <p className="py-12 text-center text-[13px] text-lavender/45">{result.message ?? 'No journals found for this field.'}</p>}
              </section>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}
