'use client';

import { motion } from 'framer-motion';
import Link from 'next/link';
import { ArrowRight, ArrowDown, Zap } from 'lucide-react';
import DotField from '@/components/fx/DotField';
import Magnetic from '@/components/fx/Magnetic';
import Reveal from '@/components/fx/Reveal';
import CountUp from '@/components/fx/CountUp';
import Button from '@/components/ui/Button';
import SentenceMorph from '@/components/landing/SentenceMorph';
import TitleMarquee from '@/components/landing/TitleMarquee';
import Pipeline from '@/components/landing/Pipeline';
import Bento from '@/components/landing/Bento';
import Footer from '@/components/site/Footer';
import SampleCards from '@/components/studio/SampleCards';

const ease = [0.16, 1, 0.3, 1] as const;

function Line({ children, delay }: { children: React.ReactNode; delay: number }) {
  return (
    <span className="block overflow-hidden pb-[0.08em]">
      <motion.span className="block" initial={{ y: '105%' }} animate={{ y: 0 }} transition={{ duration: 1.1, delay, ease }}>
        {children}
      </motion.span>
    </span>
  );
}

export default function Home() {
  return (
    <>
      {/* ------------------------------------------------------------ hero */}
      <section className="relative overflow-hidden pt-16">
        <div className="absolute inset-0 [mask-image:radial-gradient(ellipse_70%_60%_at_60%_40%,#000_30%,transparent_75%)]">
          <DotField />
        </div>
        <div aria-hidden className="absolute left-1/2 top-[-20%] h-[600px] w-[900px] -translate-x-1/2 rounded-full bg-violet/10 blur-[120px]" />

        <div className="relative mx-auto grid max-w-[1400px] items-center gap-14 px-5 pb-24 pt-20 md:px-8 lg:min-h-[calc(100vh-4rem)] lg:grid-cols-[1.05fr_1fr] lg:pb-16 lg:pt-10">
          <div>
            <motion.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 1, delay: 0.1, ease }} className="mb-8 flex flex-wrap items-center gap-4">
              <Link href="#samples" className="group relative inline-flex items-center gap-2 overflow-hidden rounded-full border border-lavender/20 bg-lavender/[0.06] py-1 pl-1 pr-3 text-[12px] text-lavender-soft transition-colors hover:border-lavender/40">
                <span className="rounded-full bg-lavender px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-ink-900">New</span>
                One-click sample papers
                <ArrowRight className="h-3 w-3 transition-transform duration-300 group-hover:translate-x-0.5" />
              </Link>
              <span className="label-mono hidden sm:inline">Dual-model research assistant</span>
            </motion.div>

            <h1 className="font-display text-[clamp(52px,7.4vw,108px)] leading-[0.95] tracking-[-0.02em] text-white">
              <Line delay={0.15}>Write the paper.</Line>
              <Line delay={0.27}>Then make every</Line>
              <Line delay={0.39}>sentence <em className="text-gradient pr-2">yours.</em></Line>
            </h1>

            <motion.p
              initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 1, delay: 0.6, ease }}
              className="mt-8 max-w-[540px] text-[17px] leading-relaxed text-lavender/65"
            >
              Kraper drafts a complete IEEE paper from your notes, grounded in 82 landmark papers.
              A second model then finds every sentence that sits too close to a source and rewrites it
              until the detector lets it go.
            </motion.p>

            <motion.div
              initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 1, delay: 0.72, ease }}
              className="mt-10 flex flex-wrap items-center gap-3"
            >
              <Magnetic><Button href="/studio/" size="lg" icon={null}>Start a paper <ArrowRight className="h-4 w-4" /></Button></Magnetic>
              <Button href="#samples" size="lg" variant="outline"><Zap className="h-4 w-4 text-lavender" />Try a sample paper</Button>
              <Button href="#pipeline" size="lg" variant="ghost">How it works <ArrowDown className="h-4 w-4" /></Button>
            </motion.div>

            <motion.dl
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 1, delay: 0.9 }}
              className="mt-14 grid max-w-[520px] grid-cols-3 gap-6 border-t hairline pt-6"
            >
              {[['Sections', '12'], ['Detection layers', '3'], ['Target flagged', '≤ 2%']].map(([k, v]) => (
                <div key={k}>
                  <dt className="label-mono !text-[10px]">{k}</dt>
                  <dd className="mt-1.5 font-display text-[28px] text-white">{v}</dd>
                </div>
              ))}
            </motion.dl>
          </div>

          <motion.div initial={{ opacity: 0, y: 24, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 1.2, delay: 0.45, ease }}>
            <SentenceMorph />
          </motion.div>
        </div>
      </section>

      <TitleMarquee />

      {/* --------------------------------------------------------- samples */}
      <section id="samples" className="relative scroll-mt-20 overflow-hidden">
        <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-30" />
        <div className="relative mx-auto max-w-[1400px] px-5 py-24 md:px-8">
          <div className="mb-12 grid gap-8 lg:grid-cols-[1fr_1fr] lg:items-end">
            <Reveal>
              <p className="label-mono flex items-center gap-2"><Zap className="h-3.5 w-3.5 text-lavender" />Zero typing</p>
              <h2 className="mt-4 font-display text-[clamp(40px,5vw,68px)] leading-[1] text-white">Pick a topic.<br /><em className="text-gradient pr-2">Watch it write.</em></h2>
            </Reveal>
            <Reveal delay={0.1}>
              <p className="max-w-xl text-[16px] leading-relaxed text-lavender/60">
                Each sample is a complete questionnaire. One click sends it through the whole pipeline: brief, retrieval,
                twelve sections, verified references and the Model II originality pass, live. Sample numbers are
                illustrative, not real results.
              </p>
            </Reveal>
          </div>
          <SampleCards hrefFor={(s) => `/studio/?sample=${s.id}`} />
        </div>
      </section>

      {/* -------------------------------------------------------- pipeline */}
      <section id="pipeline" className="relative scroll-mt-20">
        <div className="mx-auto max-w-[1400px] px-5 py-28 md:px-8">
          <div className="mb-16 grid gap-8 lg:grid-cols-[1fr_1.2fr] lg:items-end">
            <Reveal>
              <p className="label-mono">The pipeline</p>
              <h2 className="mt-4 font-display text-[clamp(40px,5vw,68px)] leading-[1] text-white">Two models.<br /><em className="text-lavender">One pass.</em></h2>
            </Reveal>
            <Reveal delay={0.1}>
              <p className="max-w-xl text-[16px] leading-relaxed text-lavender/60">
                Retrieval keeps the draft honest, but grounded writing drifts toward its sources. So the paper
                is never handed back straight from the generator: it goes through a detector, a rewriter and a
                verifier first, in a loop, and you see every change it made.
              </p>
            </Reveal>
          </div>
          <Pipeline />
        </div>
      </section>

      {/* ----------------------------------------------------------- bento */}
      <section className="relative border-t hairline">
        <div className="mx-auto max-w-[1400px] px-5 py-28 md:px-8">
          <Reveal className="mb-14 max-w-2xl">
            <p className="label-mono">The workspace</p>
            <h2 className="mt-4 font-display text-[clamp(36px,4.4vw,58px)] leading-[1.02] text-white">Built for the part after the draft.</h2>
          </Reveal>
          <Bento />
        </div>
      </section>

      {/* --------------------------------------------------------- numbers */}
      <section className="border-y hairline bg-ink-850/50">
        <div className="mx-auto grid max-w-[1400px] grid-cols-2 gap-px px-5 md:grid-cols-4 md:px-8">
          {[
            { n: 82, l: 'landmark papers in the corpus' },
            { n: 5703, l: 'retrievable passages' },
            { n: 23145, l: 'sentences the detector compares against' },
            { n: 3, l: 'candidate rewrites per flagged sentence' },
          ].map((s, i) => (
            <Reveal key={s.l} delay={i * 0.06} className="py-12 pr-6">
              <CountUp to={s.n} className="font-display text-[clamp(40px,4.5vw,64px)] leading-none text-white" />
              <p className="mt-3 max-w-[200px] text-[13px] leading-snug text-lavender/55">{s.l}</p>
            </Reveal>
          ))}
        </div>
      </section>

      {/* ------------------------------------------------------------- cta */}
      <section className="relative overflow-hidden">
        <div className="absolute inset-0 grid-bg [mask-image:radial-gradient(ellipse_at_center,#000_20%,transparent_70%)]" />
        <div className="relative mx-auto max-w-[1100px] px-5 py-32 text-center md:px-8">
          <Reveal>
            <h2 className="font-display text-[clamp(44px,6vw,88px)] leading-[0.98] text-white">
              Your next paper starts<br />with a <em className="text-gradient">paragraph.</em>
            </h2>
            <p className="mx-auto mt-6 max-w-lg text-[16px] text-lavender/60">Describe the problem, the method and what you found. Kraper handles structure, citations and originality.</p>
            <div className="mt-10 flex justify-center"><Magnetic><Button href="/studio/" size="lg">Open the studio <ArrowRight className="h-4 w-4" /></Button></Magnetic></div>
          </Reveal>
        </div>
      </section>

      <Footer />
    </>
  );
}
