'use client';

import { AnimatePresence, motion } from 'framer-motion';
import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { ArrowRight, ArrowUpRight, Loader2, Plus, Search, Trash2 } from 'lucide-react';
import Button from '@/components/ui/Button';
import Reveal from '@/components/fx/Reveal';
import SkeletonCards from '@/components/fx/Skeleton';
import Spotlight from '@/components/fx/Spotlight';
import { api } from '@/lib/api';
import { useEngine, needsSignIn } from '@/lib/engine';
import type { PaperListItem } from '@/lib/types';

const ago = (iso: string) => {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString();
};

function Originality({ p }: { p: PaperListItem }) {
  const o = p.originality;
  if (!o) return <span className="font-mono text-[11px] text-lavender/35">not checked</span>;
  const tone = o.flagged <= 2 ? 'text-orig' : o.flagged <= 8 ? 'text-para' : 'text-copy';
  return (
    <span className="flex items-baseline gap-2 font-mono text-[11px]">
      {o.rewritten > 0 && <><span className="text-lavender/40 line-through decoration-copy/40">{o.flagged_before}%</span><ArrowRight className="h-3 w-3 self-center text-lavender/30" /></>}
      <span className={`text-[15px] ${tone}`}>{o.flagged}%</span><span className="text-lavender/35">flagged</span>
    </span>
  );
}

export default function LibraryPage() {
  const { status, config, userEmail } = useEngine();
  const [papers, setPapers] = useState<PaperListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [confirm, setConfirm] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const signIn = needsSignIn(config, userEmail);

  useEffect(() => {
    if (status !== 'online' || signIn) return;
    api.papers().then((r) => setPapers(r.papers)).catch((e) => setError(e.message));
  }, [status, signIn, userEmail]);

  const shown = useMemo(() => (papers ?? []).filter((p) =>
    !q.trim() || `${p.title} ${p.domain ?? ''} ${p.research_topic ?? ''}`.toLowerCase().includes(q.toLowerCase())), [papers, q]);

  const remove = async (id: string) => {
    setDeleting(id);
    try { await api.deletePaper(id); setPapers((ps) => (ps ?? []).filter((p) => p.id !== id)); }
    catch (e) { setError((e as Error).message); }
    finally { setDeleting(null); setConfirm(null); }
  };

  return (
    <div className="mx-auto min-h-screen max-w-[1400px] px-5 pb-24 pt-32 md:px-8">
      <div className="mb-12 flex flex-wrap items-end justify-between gap-6">
        <Reveal>
          <p className="label-mono">Library</p>
          <h1 className="mt-3 font-display text-[clamp(44px,5.5vw,76px)] leading-[0.95] text-white">Your papers</h1>
          <p className="mt-4 max-w-md text-[14.5px] text-lavender/55">
            {config?.auth === 'guest'
              ? 'Saved on the server against this browser. Clear your site data and they go with it.'
              : 'Every draft, with its originality before and after Model II.'}
          </p>
        </Reveal>
        <div className="flex items-center gap-3">
          <label className="flex h-10 items-center gap-2 rounded-xl border hairline bg-ink-850/60 px-3 focus-within:border-lavender/40">
            <Search className="h-4 w-4 text-lavender/40" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search titles" className="w-44 bg-transparent text-[13.5px] text-white outline-none placeholder:text-lavender/35" />
          </label>
          <Button href="/studio/" icon={<Plus className="h-4 w-4" />}>New paper</Button>
        </div>
      </div>

      {signIn && (
        <div className="surface rounded-2xl p-10 text-center">
          <p className="text-white">Sign in to see your papers.</p>
          <div className="mt-6 flex justify-center"><Button href="/login/">Sign in</Button></div>
        </div>
      )}
      {error && <p className="mb-6 rounded-xl border border-copy/25 bg-copy/5 px-4 py-3 text-[13px] text-copy">{error}</p>}

      {!signIn && papers === null && !error && (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <SkeletonCards count={3} lines={3} height={210} className="contents" />
          <p className="col-span-full flex items-center gap-2 font-mono text-[12px] text-lavender/45"><Loader2 className="h-3.5 w-3.5 animate-spin" />{status === 'online' ? 'loading…' : 'waiting for the research engine…'}</p>
        </div>
      )}

      {papers && papers.length === 0 && (
        <div className="relative overflow-hidden rounded-3xl border hairline px-8 py-24 text-center">
          <div className="absolute inset-0 grid-bg [mask-image:radial-gradient(ellipse_at_center,#000_10%,transparent_70%)]" />
          <div className="relative">
            <p className="font-display text-[40px] text-white">Nothing here yet.</p>
            <p className="mx-auto mt-3 max-w-sm text-[14px] text-lavender/55">Describe your research in the studio. Both models run in about two minutes.</p>
            <div className="mt-8 flex justify-center"><Button href="/studio/" size="lg">Start your first paper <ArrowRight className="h-4 w-4" /></Button></div>
          </div>
        </div>
      )}

      {papers && papers.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          <AnimatePresence>
            {shown.map((p, i) => (
              <motion.div key={p.id} layout initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, scale: 0.97 }} transition={{ delay: Math.min(i * 0.04, 0.4), ease: [0.16, 1, 0.3, 1], duration: 0.6 }}
                whileHover={{ y: -4, transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] } }} whileTap={{ scale: 0.99 }}>
                <Spotlight className="surface group relative h-full rounded-2xl">
                  <Link href={`/paper/?id=${p.id}`} className="flex h-full flex-col p-6">
                    <div className="mb-5 flex items-center justify-between gap-3">
                      <span className="truncate rounded-md border hairline px-2 py-0.5 font-mono text-[10.5px] text-lavender/55">{p.domain || 'research'}</span>
                      <span className="font-mono text-[10.5px] text-lavender/35">{ago(p.updated_at || p.created_at)}</span>
                    </div>
                    <h2 className="line-clamp-3 font-display text-[23px] leading-[1.15] text-white">{p.title}</h2>
                    <div className="mt-auto flex items-end justify-between pt-8">
                      <Originality p={p} />
                      <ArrowUpRight className="h-4 w-4 text-lavender/30 transition-all group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-white" />
                    </div>
                  </Link>
                  <button
                    onClick={(e) => { e.preventDefault(); setConfirm(confirm === p.id ? null : p.id); }}
                    className="absolute right-3 top-12 grid h-8 w-8 place-items-center rounded-lg text-lavender/0 transition-colors group-hover:text-lavender/40 hover:!text-copy"
                    title="Delete"
                  ><Trash2 className="h-3.5 w-3.5" /></button>
                  <AnimatePresence>
                    {confirm === p.id && (
                      <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-4 rounded-2xl bg-ink-900/92 backdrop-blur-sm">
                        <p className="text-[14px] text-white">Delete this paper for good?</p>
                        <div className="flex gap-2">
                          <Button size="sm" variant="ghost" onClick={() => setConfirm(null)}>Keep</Button>
                          <Button size="sm" variant="danger" loading={deleting === p.id} onClick={() => remove(p.id)}>Delete</Button>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </Spotlight>
              </motion.div>
            ))}
          </AnimatePresence>
          {shown.length === 0 && <p className="col-span-full py-10 text-center text-[13px] text-lavender/45">No titles match &ldquo;{q}&rdquo;.</p>}
        </div>
      )}
    </div>
  );
}
