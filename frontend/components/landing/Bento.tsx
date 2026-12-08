'use client';

import Spotlight from '@/components/fx/Spotlight';
import Reveal from '@/components/fx/Reveal';
import { Bar } from '@/components/ui/Score';

const SECTIONS = [
  ['Abstract', 4.1], ['Introduction', 11.8], ['Related Work', 18.4], ['Methodology', 6.2], ['Results', 2.0],
] as const;

export default function Bento() {
  return (
    <div className="grid gap-4 md:grid-cols-6">
      <Reveal className="md:col-span-4">
        <Spotlight className="h-full p-7">
          <p className="label-mono">Originality report</p>
          <h3 className="mt-3 max-w-md font-display text-[30px] leading-tight text-white">Every sentence accounted for, with the page it came from.</h3>
          <div className="mt-7 grid gap-3.5 sm:grid-cols-[1fr_auto]">
            <div className="space-y-3">
              {SECTIONS.map(([name, v]) => (
                <div key={name} className="grid grid-cols-[110px_1fr_44px] items-center gap-3">
                  <span className="text-[12.5px] text-lavender/60">{name}</span>
                  <Bar value={v} />
                  <span className="text-right font-mono text-[11px] text-lavender/50">{v.toFixed(1)}%</span>
                </div>
              ))}
            </div>
            <div className="flex items-end gap-6 sm:flex-col sm:items-end sm:justify-end sm:pl-6">
              <div className="text-right"><p className="font-mono text-[10px] uppercase text-lavender/40">before</p><p className="font-display text-3xl text-copy">23.6%</p></div>
              <div className="text-right"><p className="font-mono text-[10px] uppercase text-lavender/40">after Model II</p><p className="font-display text-3xl text-orig">1.8%</p></div>
            </div>
          </div>
        </Spotlight>
      </Reveal>

      <Reveal delay={0.08} className="md:col-span-2">
        <Spotlight className="h-full p-7">
          <p className="label-mono">References</p>
          <h3 className="mt-3 font-display text-[26px] leading-tight text-white">Real sources, verified.</h3>
          <div className="mt-6 space-y-3 font-read text-[13px] leading-snug text-lavender-soft/70">
            <p><span className="text-lavender">[1]</span> A. Vaswani <i>et al.</i>, “Attention is all you need,” <i>NeurIPS</i>, 2017.</p>
            <p><span className="text-lavender">[2]</span> J. Devlin <i>et al.</i>, “BERT: Pre-training of deep bidirectional transformers,” <i>NAACL</i>, 2019.</p>
          </div>
          <p className="mt-5 font-mono text-[11px] text-orig/80">DOI resolved · 2 / 2</p>
        </Spotlight>
      </Reveal>

      <Reveal delay={0.04} className="md:col-span-2">
        <Spotlight className="h-full p-7">
          <p className="label-mono">Conference radar</p>
          <h3 className="mt-3 font-display text-[26px] leading-tight text-white">Where to send it next.</h3>
          <ul className="mt-6 space-y-2.5 text-[13px]">
            {[['ACL', '38 days'], ['EMNLP', '74 days'], ['COLING', '102 days']].map(([n, d]) => (
              <li key={n} className="flex items-center justify-between border-b hairline pb-2.5 last:border-0">
                <span className="text-white">{n}</span><span className="font-mono text-[11px] text-lavender/50">deadline in {d}</span>
              </li>
            ))}
          </ul>
        </Spotlight>
      </Reveal>

      <Reveal delay={0.1} className="md:col-span-2">
        <Spotlight className="h-full p-7">
          <p className="label-mono">Export</p>
          <h3 className="mt-3 font-display text-[26px] leading-tight text-white">IEEE LaTeX, Word, PDF.</h3>
          <div className="mt-6 flex flex-wrap gap-2">
            {['.tex', '.docx', '.pdf', '.md'].map((x) => (
              <span key={x} className="rounded-lg border hairline-strong bg-ink-950/40 px-3 py-1.5 font-mono text-[12px] text-lavender">{x}</span>
            ))}
          </div>
          <p className="mt-5 text-[13px] leading-relaxed text-lavender/55">LaTeX is rendered on the server from the saved paper, so every export matches what you edited.</p>
        </Spotlight>
      </Reveal>

      <Reveal delay={0.14} className="md:col-span-2">
        <Spotlight className="h-full p-7">
          <p className="label-mono">You stay the author</p>
          <h3 className="mt-3 font-display text-[26px] leading-tight text-white">Every rewrite is reversible.</h3>
          <p className="mt-6 text-[13px] leading-relaxed text-lavender/55">See each change next to the sentence it replaced, the source it moved away from, and the scores that let it through. Edit any section in place.</p>
        </Spotlight>
      </Reveal>
    </div>
  );
}
