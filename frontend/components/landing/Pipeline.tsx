'use client';

import { motion } from 'framer-motion';
import { useEngine } from '@/lib/engine';
import Reveal from '@/components/fx/Reveal';

type Node = { k: string; title: string; body: string; meta?: string };

function Lane({ index, name, model, nodes, loop, delay = 0 }: { index: string; name: string; model: string; nodes: Node[]; loop?: string; delay?: number }) {
  return (
    <Reveal delay={delay} className="relative">
      <div className="mb-4 flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="font-mono text-[12px] text-violet">{index}</span>
        <h3 className="font-display text-[28px] leading-none text-white">{name}</h3>
        <span className="rounded-md border hairline px-2 py-0.5 font-mono text-[11px] text-lavender/60">{model}</span>
      </div>
      <div className="relative grid gap-3 md:grid-cols-4">
        {/* connector line behind the cards */}
        <div aria-hidden className="absolute left-0 right-0 top-1/2 hidden h-px -translate-y-1/2 overflow-hidden md:block">
          <div className="h-px w-full bg-[var(--line-strong)]" />
          <motion.div
            className="absolute top-0 h-px w-40 bg-gradient-to-r from-transparent via-lavender to-transparent"
            animate={{ left: ['-10%', '110%'] }}
            transition={{ duration: 3.2, repeat: Infinity, ease: 'linear', delay }}
          />
        </div>
        {nodes.map((n, i) => (
          <motion.div
            key={n.k}
            initial={{ opacity: 0, y: 14 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true }}
            transition={{ duration: 0.7, delay: delay + i * 0.08, ease: [0.16, 1, 0.3, 1] }}
            className="surface-solid relative rounded-2xl p-5"
          >
            <div className="mb-3 flex items-center justify-between">
              <span className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-lavender/45">{n.k}</span>
              <span className="h-1.5 w-1.5 rounded-full bg-lavender/50" />
            </div>
            <p className="text-[15px] font-medium text-white">{n.title}</p>
            <p className="mt-1.5 text-[13px] leading-relaxed text-lavender/55">{n.body}</p>
            {n.meta && <p className="mt-3 font-mono text-[11px] text-lavender/40">{n.meta}</p>}
          </motion.div>
        ))}
      </div>
      {loop && (
        <div className="mt-3 flex items-center justify-end gap-2 font-mono text-[11px] text-lavender/50">
          <svg width="120" height="16" viewBox="0 0 120 16" fill="none" aria-hidden><path d="M118 2v6a6 6 0 0 1-6 6H8" stroke="rgba(192,183,232,.4)" strokeDasharray="3 3" /><path d="M12 10 8 14l4 4" stroke="rgba(192,183,232,.5)" transform="translate(0 -4)" /></svg>
          {loop}
        </div>
      )}
    </Reveal>
  );
}

export default function Pipeline() {
  const config = useEngine((s) => s.config);
  const gen = config?.pipeline.generator.model ?? 'meta-llama/llama-3.1-8b-instant';
  const rew = config?.pipeline.rewriter.model ?? gen;
  const target = config?.pipeline.target_flagged ?? 2;
  return (
    <div className="space-y-14">
      <Lane
        index="01"
        name="Model I · the drafter"
        model={gen}
        nodes={[
          { k: 'expand', title: 'Your notes, structured', body: 'Three short steps become 21 precise fields. A guard drops any sentence that adds facts you never gave.' },
          { k: 'retrieve', title: 'Grounded retrieval', body: 'Each section searches its own query over the FAISS index of the corpus, plus live OpenAlex literature.', meta: '5,703 chunks · top-5 per section' },
          { k: 'draft', title: 'Eleven sections, in parallel', body: 'Stage one writes the core sections; stage two reads them to keep results and conclusions consistent.' },
          { k: 'cite', title: 'Citations that resolve', body: 'Only sources the model was shown may be cited. Markers are renumbered and turned into IEEE references.' },
        ]}
      />
      <Lane
        index="02"
        name="Model II · the de-plagiarizer"
        model={rew}
        delay={0.15}
        loop={`re-check until ≤ ${target}% of the paper is flagged`}
        nodes={[
          { k: 'detect', title: 'Three-layer detection', body: 'Winnowed fingerprints catch copies; MiniLM and a paraphrase cross-encoder catch reworded text.', meta: 'fingerprints · MiniLM · cross-encoder' },
          { k: 'plan', title: 'Sentence targets', body: 'Flagged spans widen to whole sentences, with the source they echo and the sentences around them.' },
          { k: 'rewrite', title: 'Three candidates each', body: 'The rewriter restructures each sentence while keeping citations, numbers, terms and math intact.' },
          { k: 'verify', title: 'Accepted only if clean', body: 'A rewrite must keep its meaning and pass the same detector that flagged it, against the whole corpus.', meta: 'meaning ≥ 0.80 · ≤ 5 shared words' },
        ]}
      />
    </div>
  );
}
