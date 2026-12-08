'use client';

import { AnimatePresence, motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import DecryptText from '@/components/fx/DecryptText';

const EXAMPLES = [
  {
    section: 'II. Related Work',
    before: 'Recurrent models process tokens one after another, which prevents parallel computation within a training example.',
    after: 'Because every token waits on the one before it, recurrent networks cannot spread a single training example across parallel hardware.',
    source: 'corpus · p.2',
    sim: [0.94, 0.41],
    meaning: 0.91,
  },
  {
    section: 'III. Methodology',
    before: 'Word vectors are learned by predicting the surrounding words of every word in a large unlabeled corpus [4].',
    after: 'Each embedding is trained to anticipate the context words that appear around it, using a large corpus with no labels [4].',
    source: 'corpus · p.1',
    sim: [0.89, 0.46],
    meaning: 0.93,
  },
];

const PHASES = ['detected', 'rewriting', 'verified'] as const;

export default function SentenceMorph() {
  const [i, setI] = useState(0);
  const [phase, setPhase] = useState(0);

  useEffect(() => {
    const durations = [2600, 2000, 3400];
    const t = setTimeout(() => {
      if (phase === 2) { setPhase(0); setI((x) => (x + 1) % EXAMPLES.length); }
      else setPhase((p) => p + 1);
    }, durations[phase]);
    return () => clearTimeout(t);
  }, [phase]);

  const ex = EXAMPLES[i];
  const p = PHASES[phase];
  const tone = p === 'detected' ? 'copy' : p === 'rewriting' ? 'lavender' : 'orig';

  return (
    <div className="relative">
      <div aria-hidden className="absolute -inset-10 -z-10 rounded-[40px] bg-[radial-gradient(closest-side,rgba(129,118,175,0.28),transparent)] blur-2xl" />
      <div className="surface relative overflow-hidden rounded-[22px]">
        <div className="flex items-center justify-between border-b hairline px-5 py-3">
          <div className="flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full bg-white/10" /><span className="h-2.5 w-2.5 rounded-full bg-white/10" /><span className="h-2.5 w-2.5 rounded-full bg-white/10" />
          </div>
          <span className="font-mono text-[11px] text-lavender/50">paper.tex · {ex.section}</span>
          <span className="font-mono text-[11px] text-lavender/40">Model II</span>
        </div>

        <div className="space-y-3 px-6 py-6 font-read text-[15.5px] leading-[1.75] text-lavender-soft/70">
          <p className="text-lavender-soft/45">Sequence models have long dominated language tasks, and their limits are well documented.</p>
          <p className="relative">
            <span className={`relative rounded-[3px] transition-colors duration-700 ${p === 'detected' ? 'bg-copy/15 text-white' : p === 'rewriting' ? 'bg-lavender/10 text-white' : 'bg-orig/12 text-white'}`}>
              {p === 'rewriting' && (
                <span className="pointer-events-none absolute inset-0 overflow-hidden rounded-[3px]">
                  <span className="absolute inset-y-0 w-1/3 bg-gradient-to-r from-transparent via-lavender/30 to-transparent animate-scan" />
                </span>
              )}
              <DecryptText from={ex.before} to={ex.after} play={phase === 2} duration={1500} />
            </span>
          </p>
          <p className="text-lavender-soft/45">This motivates architectures that relate all positions of a sequence at once.</p>
        </div>

        <div className="border-t hairline px-5 py-4">
          <AnimatePresence mode="wait">
            <motion.div
              key={`${i}-${p}`}
              initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.35 }}
              className="flex flex-wrap items-center gap-x-4 gap-y-2 font-mono text-[11.5px]"
            >
              <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 uppercase tracking-wider ${tone === 'copy' ? 'bg-copy/12 text-copy' : tone === 'orig' ? 'bg-orig/12 text-orig' : 'bg-lavender/10 text-lavender'}`}>
                <span className={`h-1.5 w-1.5 rounded-full ${tone === 'copy' ? 'bg-copy' : tone === 'orig' ? 'bg-orig' : 'bg-lavender animate-pulse-dot'}`} />
                {p === 'detected' ? 'too close to source' : p === 'rewriting' ? 'rewriting · 3 candidates' : 'original'}
              </span>
              {p === 'detected' && <><span className="text-lavender/55">similarity <b className="text-copy">{ex.sim[0].toFixed(2)}</b></span><span className="text-lavender/40">{ex.source}</span></>}
              {p === 'rewriting' && <span className="text-lavender/55">keeping [n] citations, numbers, terms</span>}
              {p === 'verified' && <><span className="text-lavender/55">source sim <b className="text-orig">{ex.sim[1].toFixed(2)}</b></span><span className="text-lavender/55">meaning kept <b className="text-white">{ex.meaning.toFixed(2)}</b></span></>}
            </motion.div>
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}
