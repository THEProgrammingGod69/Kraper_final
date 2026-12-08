'use client';

import Link from 'next/link';
import { motion } from 'framer-motion';
import { ArrowUpRight, Loader2 } from 'lucide-react';
import { SAMPLES, type Sample } from '@/lib/samples';

type Props = {
  /** Link mode (landing page): each card opens the studio and starts the run. */
  hrefFor?: (s: Sample) => string;
  /** Button mode (studio): start the run in place. */
  onPick?: (s: Sample) => void;
  busyId?: string | null;
  disabled?: boolean;
  className?: string;
};

function CardBody({ s, busy }: { s: Sample; busy: boolean }) {
  return (
    <>
      <span aria-hidden className="pointer-events-none absolute -right-10 -top-10 h-32 w-32 rounded-full bg-lavender/[0.06] blur-2xl transition-opacity duration-500 group-hover:opacity-100 opacity-0" />
      <span className={`font-mono text-[10.5px] uppercase tracking-[0.08em] ${s.tone}`}>{s.field}</span>
      <span className="mt-2 block font-display text-[21px] leading-[1.15] text-white">{s.title}</span>
      <span className="mt-2 block text-[12.5px] leading-relaxed text-lavender/55">{s.blurb}</span>
      <span className="mt-auto flex items-center justify-between pt-5 text-[12.5px] font-medium text-lavender">
        {busy ? <span className="flex items-center gap-2"><Loader2 className="h-3.5 w-3.5 animate-spin" />Starting…</span> : <span>Generate this paper</span>}
        <span className="grid h-7 w-7 place-items-center rounded-full border hairline-strong transition-all duration-500 group-hover:rotate-45 group-hover:border-lavender/50 group-hover:bg-lavender group-hover:text-ink-900">
          <ArrowUpRight className="h-3.5 w-3.5" />
        </span>
      </span>
    </>
  );
}

/** The one-click sample papers, as links (landing) or buttons (studio). */
export default function SampleCards({ hrefFor, onPick, busyId, disabled, className = '' }: Props) {
  const cls = 'group surface card-lift focus-ring relative flex h-full min-h-[210px] w-full flex-col overflow-hidden rounded-2xl p-5 text-left disabled:cursor-not-allowed disabled:opacity-50';
  return (
    <div className={`grid gap-3 sm:grid-cols-2 xl:grid-cols-4 ${className}`}>
      {SAMPLES.map((s, i) => (
        <motion.div key={s.id} initial={{ opacity: 0, y: 14 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true }} transition={{ delay: i * 0.07, duration: 0.6, ease: [0.16, 1, 0.3, 1] }}>
          {hrefFor ? (
            <Link href={hrefFor(s)} className={cls}><CardBody s={s} busy={false} /></Link>
          ) : (
            <button type="button" onClick={() => onPick?.(s)} disabled={disabled} className={cls}><CardBody s={s} busy={busyId === s.id} /></button>
          )}
        </motion.div>
      ))}
    </div>
  );
}
