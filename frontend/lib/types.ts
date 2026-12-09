export type ResearchType =
  | 'Experimental/Empirical' | 'Design/Implementation' | 'Theoretical/Conceptual'
  | 'Simulation-based' | 'Hypothetical/Proposed' | 'Survey/Review';
export type CompletionStatus = 'Completed' | 'Hypothetical' | 'Partially complete';

export interface Author { name: string; email: string; department: string; institution: string }

export interface Draft {
  authors: Author[];
  research_topic: string;
  domain: string;
  research_type: ResearchType | '';
  completion_status: CompletionStatus | '';
  problem_statement: string;
  contribution: string;
  approach: string;
  data_and_tools: string;
  baselines: string;
  results: string;
  interpretation: string;
  limitations_and_future: string;
  formal_problem_def: string;
  ethical_considerations: string;
  special_requirements: string;
}

export const EXPANDED_FIELD_KEYS = [
  'problem_importance', 'specific_problem', 'background_info', 'objectives',
  'approach_overview', 'system_workflow', 'algorithms', 'architecture_details',
  'dataset_details', 'tools_used',
  'related_approaches', 'comparison_baselines', 'prior_limitations', 'validation_method',
  'key_results', 'quantitative_results', 'result_interpretation', 'comparison_analysis',
  'current_limitations', 'future_work', 'conclusion_summary',
] as const;
export type ExpandedKey = (typeof EXPANDED_FIELD_KEYS)[number];
export type ExpandedFields = Record<ExpandedKey, string>;

export interface Expansion {
  fields: ExpandedFields;
  removed: { field: string; sentence: string; unsupported: string[] }[];
  restored: { field: string; sentence: string; from: string }[];
  /** True when the LLM was unavailable and answers were mapped directly. */
  degraded?: boolean;
  reason?: string;
}

export interface ModelRef { provider: string; model: string }

export interface PublicConfig {
  auth: 'supabase' | 'guest';
  demo: boolean;
  pipeline: {
    generator: ModelRef;
    rewriter: ModelRef;
    detector: { checker: string; embedding_model: string; cross_encoder: string | null };
    auto_deplagiarize: boolean;
    target_flagged: number;
    max_rounds: number;
  };
  corpus: { chunks: number; papers: number | null; retrieval_live: boolean };
}

export type Verdict = 'uncited_copy' | 'needs_quotes' | 'uncited_paraphrase' | 'cited_paraphrase' | 'quoted';

export interface Match {
  type: 'verbatim' | 'paraphrase';
  verdict: Verdict;
  start: number;
  end: number;
  words: number;
  source_id: string;
  page: number | null;
  source_text: string;
  similarity: number | null;
  lexical: number | null;
  paraphrase_score: number | null;
}

export interface ReportSection {
  section_key: string;
  heading: string;
  content: string;
  words: number;
  similarity: number;
  verbatim: number;
  paraphrase: number;
  flagged: number;
  matches: Match[];
}

export interface ReportSource {
  id: string; kind: 'corpus' | 'literature'; title: string; file: string | null; doi: string | null;
  pages: number[]; words: number; matches: number; shingle_overlap: number;
}

export interface Summary {
  words: number; similarity: number; verbatim: number; paraphrase: number; flagged: number;
  sections_checked: number; verdicts: Partial<Record<Verdict, number>>; corpus_chunks: number; literature_checked: number;
}

export interface Report {
  checker_version: string;
  checked_at: string;
  duration_ms: number;
  summary: Summary;
  sources: ReportSource[];
  sections: ReportSection[];
  skipped: { section_key: string; heading: string | null; reason: string }[];
  notes: string[];
}

export interface Change {
  round: number;
  section_key: string;
  heading: string;
  verdict: Verdict;
  type: 'verbatim' | 'paraphrase';
  source_id: string;
  source_title: string;
  source_text: string;
  original: string;
  rewritten: string | null;
  status: 'rewritten' | 'unresolved' | 'failed';
  reason: string;
  attempts: number;
  before: { similarity: number | null };
  after: { meaning?: number; source_similarity?: number; lexical?: number; shared_run?: number; flagged?: boolean; risk?: number };
  duration_ms: number;
}

export interface Deplagiarization {
  model: ModelRef;
  rounds: number;
  before: Summary;
  after: Summary;
  rewritten: number;
  unresolved: number;
  changes: Change[];
  changed_sections: string[];
  tokens: { prompt: number; completion: number; calls: number };
  duration_ms: number;
}

export interface Originality {
  similarity_before: number; flagged_before: number; similarity: number; flagged: number;
  rewritten: number; unresolved: number; rounds: number; rewriter: ModelRef | null; checked_at: string;
}

export type FormattingMode = 'IEEE' | 'SPRINGER';

export const FORMATS: { id: FormattingMode; label: string; sub: string }[] = [
  { id: 'IEEE', label: 'IEEE', sub: 'Conference, two columns, US Letter' },
  { id: 'SPRINGER', label: 'Springer LNCS', sub: 'Lecture Notes, one column, A4' },
];

export interface FlowNode { id: string; label: string; shape?: string }
export interface FlowEdge { from: string; to: string; label?: string }

/** A figure or table from Model III. Placed in the text by [[FIGURE id]] / [[TABLE id]] markers. */
export interface FigureItem {
  id: string;
  kind: 'figure' | 'table';
  type: string;
  section_key: string;
  caption: string;
  table?: { columns: string[]; rows: string[][]; align?: ('left' | 'right' | 'center')[] } | null;
  flowchart?: { nodes: FlowNode[]; edges: FlowEdge[]; direction?: string } | null;
  svg?: string | null;
  source?: string | null;
}

export interface PaperListItem {
  id: string; title: string; domain: string | null; research_topic: string | null; status: string;
  formatting_mode: string; created_at: string; updated_at: string; last_generated_at: string | null;
  originality: Originality | null;
}

export interface Section { section_key: string; heading: string; display_order: number; content: string | null; status: string }

export interface Reference {
  position: number; raw_citation: string; title: string | null; doi: string | null; url: string | null;
  source: string; is_verified: boolean;
}

export interface PaperDetail {
  paper: PaperListItem;
  authors: { position: number; name: string; email: string | null; department: string | null; institution: string | null }[];
  sections: Section[];
  references: Reference[];
  metadata: {
    model?: string; provider?: string; processing_time_ms?: number; retrieved_chunks?: number;
    failed_sections?: string[]; originality?: Originality; deplagiarization?: Deplagiarization;
    citations?: { references?: number; verified?: number };
    sources?: { source: string; page: number; title: string }[];
  };
  report: Report | null;
  figures: FigureItem[];
}

export interface Conference {
  id: string; external_id: string; acronym: string | null; name: string; description: string | null;
  location: string | null; dates_text: string | null; starts_on: string | null; ends_on: string | null;
  submission_deadline: string | null; deadline_text: string | null; website: string | null;
  impact_factor: number | null; h_index: number | null; ranking: string | null; source: string;
  raw?: { description_source?: string; sources?: Record<string, { url?: string; id?: string }> };
}

// ---- Idea check (recommender) ---------------------------------------------
export interface SimilarWork {
  title: string; year: number | null; venue: string | null; cited_by: number | null; url: string | null;
  similarity: number | null; source: string; abstract: string;
}
export interface IdeaCheck {
  title: string; domain: string; overall: number;
  verdict: 'worth_doing' | 'refine' | 'reconsider'; verdict_label: string;
  scores: { novelty: number; activity: number | null; feasibility?: number; impact?: number; clarity?: number };
  weights: Record<string, number>;
  novelty: { tier: 'near_duplicate' | 'close' | 'related' | 'novel'; label: string; closest_similarity: number | null; close_matches: number; candidates_checked: number };
  similar: SimilarWork[];
  activity: { series: { year: number; works: number }[]; total: number; growth: number | null; score: number } | null;
  assessment: { feasibility: number; impact: number; clarity: number; summary: string; strengths: string[]; risks: string[]; differentiate: string[] } | null;
  notes: string[]; duration_ms?: number;
}

// ---- Journal finder ---------------------------------------------------------
export interface Journal {
  name: string; publisher: string | null; issn: string[]; homepage: string | null; link: string | null;
  h_index: number | null; mean_citedness_2y: number | null; works_count: number | null;
  open_access: boolean | null; apc_usd: number | null; subjects: string[]; sources: Record<string, string>;
  relevance?: number;
}
export interface JournalCall {
  name: string; acronym: string | null; submission_deadline: string | null; deadline_text: string | null;
  website: string | null; wikicfp_id: string; wikicfp_url: string;
}
export interface JournalResult {
  status: string; query: string; journals: Journal[]; calls: JournalCall[];
  sources: Record<string, { status: string; count: number; detail: string | null }>;
  cached?: boolean; message?: string; duration_ms?: number;
}
