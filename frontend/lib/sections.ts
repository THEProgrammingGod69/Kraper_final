// Mirrors rag_service/config/sections.py (display order).
export const SECTIONS = [
  { key: 'abstract', heading: 'Abstract', roman: '' },
  { key: 'keywords', heading: 'Keywords', roman: '' },
  { key: 'introduction', heading: 'Introduction', roman: 'I' },
  { key: 'related_work', heading: 'Related Work', roman: 'II' },
  { key: 'problem_formulation', heading: 'Problem Formulation', roman: 'III' },
  { key: 'methodology', heading: 'Methodology', roman: 'IV' },
  { key: 'experimental_setup', heading: 'Experimental Setup', roman: 'V' },
  { key: 'system_architecture', heading: 'System Architecture', roman: 'VI' },
  { key: 'results_and_discussion', heading: 'Results and Discussion', roman: 'VII' },
  { key: 'limitations_and_future_scope', heading: 'Limitations and Future Scope', roman: 'VIII' },
  { key: 'conclusion', heading: 'Conclusion', roman: 'IX' },
  { key: 'references', heading: 'References', roman: '' },
] as const;

export const romanFor = (key: string) => SECTIONS.find((s) => s.key === key)?.roman ?? '';

export const VERDICT_LABEL: Record<string, string> = {
  uncited_copy: 'Copied, uncited',
  needs_quotes: 'Copied, needs quotes',
  uncited_paraphrase: 'Close paraphrase',
  cited_paraphrase: 'Cited paraphrase',
  quoted: 'Quoted',
};

export const isCopy = (v: string) => v === 'uncited_copy' || v === 'needs_quotes';
export const isFlagged = (v: string) => v === 'uncited_copy' || v === 'needs_quotes' || v === 'uncited_paraphrase';
