import type { Draft, ExpandedKey } from './types';

export const RESEARCH_TYPES = [
  { value: 'Experimental/Empirical', label: 'Experimental', desc: 'You ran experiments and measured results' },
  { value: 'Design/Implementation', label: 'Design & build', desc: 'You built a system or prototype' },
  { value: 'Theoretical/Conceptual', label: 'Theoretical', desc: 'A new framework, model or proof' },
  { value: 'Simulation-based', label: 'Simulation', desc: 'Computer modelling of a system' },
  { value: 'Hypothetical/Proposed', label: 'Proposed', desc: 'Designed but not yet implemented' },
  { value: 'Survey/Review', label: 'Survey', desc: 'An analysis of existing research' },
] as const;

export const COMPLETION = [
  { value: 'Completed', label: 'Completed', desc: 'Real results' },
  { value: 'Partially complete', label: 'Partial', desc: 'Some parts measured' },
  { value: 'Hypothetical', label: 'Hypothetical', desc: 'Expected outcomes' },
] as const;

export const EXPANDED_GROUPS: { title: string; fields: [ExpandedKey, string][] }[] = [
  { title: 'Problem', fields: [['background_info', 'Background'], ['problem_importance', 'Why it matters'], ['specific_problem', 'Specific problem'], ['objectives', 'Objectives']] },
  { title: 'Method', fields: [['approach_overview', 'Approach'], ['system_workflow', 'Workflow'], ['algorithms', 'Algorithms'], ['architecture_details', 'Architecture'], ['dataset_details', 'Dataset'], ['tools_used', 'Tools'], ['validation_method', 'Validation']] },
  { title: 'Related work', fields: [['related_approaches', 'Related approaches'], ['prior_limitations', 'Limits of prior work'], ['comparison_baselines', 'Baselines']] },
  { title: 'Results', fields: [['key_results', 'Key results'], ['quantitative_results', 'Quantitative'], ['result_interpretation', 'Interpretation'], ['comparison_analysis', 'Comparison']] },
  { title: 'Conclusion', fields: [['current_limitations', 'Limitations'], ['future_work', 'Future work'], ['conclusion_summary', 'Summary']] },
];

// Labels must match APPROACH_LABELS in rag_service/core/input_expansion.py.
export const APPROACH_TEMPLATE = 'Overview:\n\n\nWorkflow (input → output):\n\n\nAlgorithms & why:\n';
const TEMPLATE_LABEL_RE = /^\s*(overview|workflow[^:\n]*|algorithms?[^:\n]*)\s*:\s*$/gim;
export const stripApproachTemplate = (text = '') => text.replace(TEMPLATE_LABEL_RE, '').trim();

export const isHypothetical = (d: Partial<Draft>) =>
  d.completion_status === 'Hypothetical' || d.research_type === 'Hypothetical/Proposed';

const AREA_DOMAINS: [string, RegExp][] = [
  ['Cybersecurity', /phishing|malware|intrusion|cyber|security|attack|encrypt|cryptograph|authentication|fraud|spam|vulnerab/],
  ['Healthcare / Biomedical Engineering', /medical|health|disease|patient|clinical|cancer|diagnos|\becg\b|\beeg\b|\bmri\b|x-ray|drug|biomedical/],
  ['Computer Vision', /image|\bvision|video|object detection|segmentation|\bfac(e|ial)\b|camera|visual/],
  ['Natural Language Processing', /natural language|\bnlp\b|\btext|sentiment|translation|chatbot|language model|speech|summari[sz]/],
  ['Internet of Things', /\biot\b|internet of things|sensor|embedded|smart home|wearable/],
  ['Computer Networks', /network|\b5g\b|routing|wireless|\bsdn\b|protocol|bandwidth|packet/],
  ['Robotics', /robot|drone|\buav\b|autonomous vehicle|navigation/],
  ['Blockchain', /blockchain|smart contract|cryptocurrenc/],
  ['Finance / FinTech', /stock|financ|trading|credit|\bbank|loan/],
  ['Energy Systems', /energy|solar|battery|power grid|smart grid|renewable/],
  ['Agriculture', /\bcrop|agricultur|\bfarm|\bsoil\b|plant disease/],
  ['Education Technology', /student|education|e-learning|learning management/],
];
const METHOD_DOMAINS: [string, RegExp][] = [
  ['Machine Learning', /machine learning|deep learning|neural|\bcnn\b|\blstm\b|transformer|classif|regression|reinforcement|\bgan\b/],
  ['Data Science', /data analy|analytics|big data|visuali[sz]ation|clustering|data mining/],
  ['Software Engineering', /software|testing|microservice|devops|\bapi\b/],
];

export function suggestDomain(topic = ''): string {
  const text = topic.toLowerCase().replace(/neural networks?/g, 'neural');
  for (const [domain, re] of [...AREA_DOMAINS, ...METHOD_DOMAINS]) if (re.test(text)) return domain;
  return '';
}

const filled = (v?: string) => Boolean(v && v.trim());

export function missingForStep(step: number, d: Partial<Draft>): string[] {
  const m: string[] = [];
  if (step === 0) {
    if (!filled(d.research_topic)) m.push('Research topic');
    if (!filled(d.domain)) m.push('Domain');
    if (!d.research_type) m.push('Type of work');
    if (!d.completion_status) m.push('Completion status');
    if (!filled(d.problem_statement)) m.push('Problem');
    if (!filled(d.contribution)) m.push('Main contribution');
  } else if (step === 1) {
    if (!stripApproachTemplate(d.approach)) m.push('Approach');
    if (!filled(d.data_and_tools)) m.push('Data and tools');
    if (!filled(d.baselines)) m.push('Baselines and related work');
  } else if (step === 2) {
    if (!filled(d.results)) m.push(isHypothetical(d) ? 'Expected outcomes' : 'Results');
    else if (!isHypothetical(d) && !/\d/.test(d.results!)) m.push('Results need at least one number');
    if (!filled(d.interpretation)) m.push('Interpretation');
    if (!filled(d.limitations_and_future)) m.push('Limitations and future work');
  }
  return m;
}

export const FORM_FIELDS = [
  'domain', 'research_topic', 'research_type', 'completion_status',
  'problem_statement', 'contribution', 'approach', 'data_and_tools', 'baselines',
  'results', 'interpretation', 'limitations_and_future',
  'formal_problem_def', 'ethical_considerations', 'special_requirements',
] as const;

export function formAnswers(d: Partial<Draft>) {
  return Object.fromEntries(FORM_FIELDS.map((k) => [k, (d[k] as string | undefined) ?? ''])) as Record<(typeof FORM_FIELDS)[number], string>;
}

export function answersKey(d: Partial<Draft>) {
  return JSON.stringify(formAnswers(d));
}

export const SAMPLE: Partial<Draft> = {
  research_topic: 'Detecting fake news on social media with a hybrid CNN-LSTM model',
  domain: 'Natural Language Processing',
  research_type: 'Experimental/Empirical',
  completion_status: 'Completed',
  problem_statement: 'False news spreads faster than corrections on social platforms and shapes public opinion before fact-checkers can respond. Manual fact-checking does not scale to millions of posts per day, and keyword filters miss reworded claims.',
  contribution: 'A hybrid CNN-LSTM classifier that reads both the wording of a post and the order of its sentences, reaching 94.2% accuracy on FakeNewsNet while running in 45 ms per article.',
  approach: 'Overview:\nWord embeddings feed a convolutional layer that picks up local phrasing cues; an LSTM then models how claims unfold across the article.\n\nWorkflow (input → output):\nRaw article → tokenisation and GloVe embeddings → 1D CNN with max pooling → bidirectional LSTM → dense layer → real / fake probability.\n\nAlgorithms & why:\nCNN for n-gram style features, BiLSTM for long-range context, dropout of 0.5 against overfitting.',
  data_and_tools: 'FakeNewsNet (PolitiFact and GossipCop), 23,196 labelled articles, 80/10/10 split. Python 3.11, TensorFlow 2.15, trained on a single T4 GPU in Google Colab.',
  baselines: 'Compared against an SVM on TF-IDF features, a plain LSTM, and fine-tuned BERT-base. Earlier work relies on hand-crafted features or ignores sentence order.',
  results: 'Accuracy 94.2% vs 87.3% for BERT-base and 72.1% for the SVM. F1 0.93. Inference 45 ms per article vs 210 ms for BERT-base.',
  interpretation: 'Combining local phrasing with sentence order catches reworded claims that keyword models miss, and the smaller model is fast enough for live moderation queues.',
  limitations_and_future: 'Only English text was tested. Images and user networks are ignored. Next: multilingual training, adding propagation graphs, and testing on newer 2025 datasets.',
};
