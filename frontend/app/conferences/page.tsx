'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useState } from 'react';
import { ArrowUpRight, CalendarClock, Loader2, MapPin, RefreshCw, Search } from 'lucide-react';
import Button from '@/components/ui/Button';
import Reveal from '@/components/fx/Reveal';
import SkeletonCards from '@/components/fx/Skeleton';
import { api, wikicfpLink } from '@/lib/api';
import { useDraft } from '@/lib/draft';
import { useEngine, needsSignIn } from '@/lib/engine';
import type { Conference } from '@/lib/types';

const SUGGESTED = ['computer vision', 'natural language processing', 'machine learning', 'robotics', 'cybersecurity', 'internet of things', 'data mining', 'software engineering'];

function daysUntil(iso: string | null) {
  if (!iso) return null;
  return Math.ceil((new Date(iso).getTime() - Date.now()) / 86400000);
}

/**
 * The address that opens the conference itself: the organisers' site when known; for a WikiCFP
 * call, the server looks the organisers' link up on click; otherwise a search that lands on the
 * venue's first result.
 */
function venueLink(c: Conference): { href: string; label: string } {
  if (c.website) return { href: c.website, label: 'Visit website' };
  const wikicfp = c.raw?.sources?.wikicfp;
  if (wikicfp?.id) return { href: wikicfpLink(wikicfp.id), label: 'Visit website' };
  const q = `${c.acronym ? `${c.acronym} ` : ''}${c.name} conference`;
  return { href: `https://duckduckgo.com/?q=${encodeURIComponent(`! ${q}`)}`, label: 'Find website' };
}

function ConferenceCard({ c, i }: { c: Conference; i: number }) {
  const left = daysUntil(c.submission_deadline);
  const link = venueLink(c);
  const cfp = c.raw?.sources?.wikicfp?.url;
  const urgent = left !== null && left >= 0 && left <= 21;
  return (
    <motion.article initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.035, 0.5), duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
      whileHover={{ y: -3, transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] } }}
      className="surface group grid gap-5 rounded-2xl p-6 transition-[border-color,box-shadow] duration-300 hover:border-lavender/20 hover:shadow-[0_24px_60px_-30px_rgba(129,118,175,0.55)] md:grid-cols-[1fr_auto]">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          {c.acronym && <span className="rounded-md bg-lavender/10 px-2 py-0.5 font-mono text-[11px] text-lavender">{c.acronym}</span>}
          {c.ranking && <span className="rounded-md border hairline px-2 py-0.5 font-mono text-[10.5px] text-lavender/60">rank {c.ranking}</span>}
          {c.h_index != null && <span className="font-mono text-[10.5px] text-lavender/40">h-index {c.h_index}</span>}
        </div>
        <h3 className="mt-3 font-display text-[22px] leading-tight text-white"><a href={link.href} target="_blank" rel="noreferrer" className="hover:underline">{c.name}</a></h3>
        {c.description && <p className="mt-2 line-clamp-2 text-[13px] leading-relaxed text-lavender/55">{c.description}</p>}
        <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1.5 text-[12.5px] text-lavender/55">
          {(c.dates_text || c.starts_on) && <span className="flex items-center gap-1.5"><CalendarClock className="h-3.5 w-3.5 text-lavender/35" />{c.dates_text || c.starts_on}</span>}
          {c.location && <span className="flex items-center gap-1.5"><MapPin className="h-3.5 w-3.5 text-lavender/35" />{c.location}</span>}
        </div>
      </div>
      <div className="flex flex-row items-end justify-between gap-4 md:flex-col md:items-end">
        <div className="text-right">
          <p className="font-mono text-[10px] uppercase text-lavender/40">submission</p>
          {left !== null && left >= 0
            ? <p className={`font-display text-[30px] leading-none ${urgent ? 'text-para' : 'text-white'}`}>{left}<span className="ml-1 text-[14px] text-lavender/45">days</span></p>
            : <p className="text-[13px] text-lavender/60">{c.deadline_text || 'not announced'}</p>}
          {c.submission_deadline && <p className="mt-1 font-mono text-[10.5px] text-lavender/40">{new Date(c.submission_deadline).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}</p>}
        </div>
        <div className="flex flex-col items-end gap-1.5">
          <a href={link.href} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 rounded-lg border hairline px-3 py-1.5 text-[12.5px] text-lavender/80 transition-colors hover:border-lavender/40 hover:text-white">
            {link.label} <ArrowUpRight className="h-3.5 w-3.5" />
          </a>
          {cfp && <a href={cfp} target="_blank" rel="noreferrer" className="text-[11.5px] text-lavender/45 hover:text-white">Call for papers</a>}
        </div>
      </div>
    </motion.article>
  );
}

export default function ConferencesPage() {
  const { status, config, userEmail } = useEngine();
  const draftDomain = useDraft((s) => s.draft.domain);
  const [domain, setDomain] = useState(draftDomain || '');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{ q: string; data: Conference[]; status: string; message?: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const signIn = needsSignIn(config, userEmail);

  const search = async (q = domain, refresh = false) => {
    if (!q.trim()) return;
    setDomain(q); setLoading(true); setError(null);
    try {
      const r = await api.conferences(q.trim(), refresh);
      const data = [...r.data].sort((a, b) => (a.submission_deadline ?? '9999').localeCompare(b.submission_deadline ?? '9999'));
      setResult({ q, data, status: r.status, message: r.message });
    } catch (e) { setError((e as Error).message); setResult(null); }
    finally { setLoading(false); }
  };

  return (
    <div className="mx-auto min-h-screen max-w-[1100px] px-5 pb-24 pt-32 md:px-8">
      <Reveal>
        <p className="label-mono">Conference finder</p>
        <h1 className="mt-3 font-display text-[clamp(44px,5.5vw,76px)] leading-[0.95] text-white">Where to send it.</h1>
        <p className="mt-4 max-w-lg text-[14.5px] text-lavender/55">Upcoming venues for your field, pulled live from public calendars and sorted by submission deadline. If no source answers, you get nothing rather than a guess.</p>
      </Reveal>

      <form onSubmit={(e) => { e.preventDefault(); search(); }} className="mt-10 flex flex-col gap-3 sm:flex-row">
        <label className="flex h-12 flex-1 items-center gap-3 rounded-2xl border hairline bg-ink-850/60 px-4 focus-within:border-lavender/40 focus-within:ring-4 focus-within:ring-lavender/10">
          <Search className="h-4 w-4 text-lavender/40" />
          <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="e.g. computer vision" className="flex-1 bg-transparent text-[15px] text-white outline-none placeholder:text-lavender/35" />
        </label>
        <Button size="lg" type="submit" loading={loading} disabled={signIn || status !== 'online' || !domain.trim()}>Find venues</Button>
      </form>
      <div className="mt-4 flex flex-wrap gap-2">
        {SUGGESTED.map((s) => (
          <button key={s} onClick={() => search(s)} disabled={loading || signIn} className="rounded-full border hairline px-3 py-1 text-[12px] text-lavender/55 transition-colors hover:border-lavender/30 hover:text-white disabled:opacity-40">{s}</button>
        ))}
      </div>
      {signIn && <p className="mt-6 text-[13px] text-para">Sign in to search conferences.</p>}

      <div className="mt-12">
        {error && <p className="rounded-xl border border-copy/25 bg-copy/5 px-4 py-3 text-[13px] text-copy">{error}</p>}
        {loading && !result && (
          <>
            <p className="flex items-center gap-2 font-mono text-[12px] text-lavender/50"><Loader2 className="h-3.5 w-3.5 animate-spin" />querying calendars… the first search for a field takes about 10 s</p>
            <SkeletonCards count={3} className="mt-6 space-y-4" />
          </>
        )}
        <AnimatePresence mode="wait">
          {result && (
            <motion.div key={result.q} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
              <div className="mb-5 flex items-center justify-between">
                <p className="text-[13px] text-lavender/55"><span className="text-white">{result.data.length}</span> upcoming venue{result.data.length === 1 ? '' : 's'} for &ldquo;{result.q}&rdquo; <span className="ml-2 font-mono text-[10.5px] text-lavender/35">{result.status}</span></p>
                <button onClick={() => search(result.q, true)} disabled={loading} className="flex items-center gap-1.5 text-[12px] text-lavender/50 hover:text-white disabled:opacity-40"><RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />Refresh</button>
              </div>
              <div className="space-y-3">{result.data.map((c, i) => <ConferenceCard key={c.id ?? c.external_id} c={c} i={i} />)}</div>
              {result.data.length === 0 && <p className="py-12 text-center text-[13px] text-lavender/45">{result.message ?? 'No upcoming venues found for this field.'}</p>}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}
