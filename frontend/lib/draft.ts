'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { Draft, Expansion, FormattingMode } from './types';
import { APPROACH_TEMPLATE } from './questionnaire';

export const EMPTY_DRAFT: Draft = {
  authors: [{ name: '', email: '', department: '', institution: '' }],
  research_topic: '', domain: '', research_type: '', completion_status: '',
  problem_statement: '', contribution: '', approach: APPROACH_TEMPLATE, data_and_tools: '', baselines: '',
  results: '', interpretation: '', limitations_and_future: '',
  formal_problem_def: '', ethical_considerations: '', special_requirements: '',
};

type DraftState = {
  draft: Draft;
  step: number;
  expansion: (Expansion & { key: string }) | null;
  deplagiarize: boolean;
  format: FormattingMode;
  set: <K extends keyof Draft>(k: K, v: Draft[K]) => void;
  patch: (d: Partial<Draft>) => void;
  setStep: (s: number) => void;
  setExpansion: (e: (Expansion & { key: string }) | null) => void;
  setDeplagiarize: (v: boolean) => void;
  setFormat: (f: FormattingMode) => void;
  reset: () => void;
};

export const useDraft = create<DraftState>()(
  persist(
    (set) => ({
      draft: EMPTY_DRAFT,
      step: 0,
      expansion: null,
      deplagiarize: true,
      format: 'IEEE',
      set: (k, v) => set((s) => ({ draft: { ...s.draft, [k]: v } })),
      patch: (d) => set((s) => ({ draft: { ...s.draft, ...d } })),
      setStep: (step) => set({ step }),
      setExpansion: (expansion) => set({ expansion }),
      setDeplagiarize: (deplagiarize) => set({ deplagiarize }),
      setFormat: (format) => set({ format }),
      reset: () => set({ draft: EMPTY_DRAFT, step: 0, expansion: null }),
    }),
    { name: 'kraper.draft.v3' },
  ),
);
