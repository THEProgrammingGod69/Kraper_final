"""
The twelve paper sections, in display order.

Single source of truth for the generator (core/rag_pipeline.py) and the data
layer (core/db.py). `key` is what lands in paper_sections.section_key, so it must
satisfy the schema's slug check: ^[a-z0-9_]+$. `heading` is what the prompts,
the API response and the reader see. display_order is the tuple index (0-11).

Generation runs in stages (see RAGPipeline.generate_sections):
  1 - depends only on the questionnaire; all run in parallel
  2 - runs after stage 1, with the `prior` stage-1 sections in its prompt
  3 - references: not written by the LLM (llm=False). core/citations.py builds
      it from the sources the other sections actually cited.

`cites` says whether a section may carry [n] citations at all (abstracts and
keyword lists do not, in IEEE style).

Retrieval is per section: `query_hint` plus the questionnaire fields in
`query_fields` (most specific first, since the embedder truncates long queries)
form the search query, so Methodology retrieves methods chunks rather than
whatever matched the topic generally.
"""

import re
from typing import NamedTuple


class Section(NamedTuple):
    key: str
    heading: str
    max_tokens: int
    stage: int
    query_hint: str
    query_fields: tuple
    prior: tuple = ()
    llm: bool = True
    cites: bool = True


SECTIONS = (
    # Front matter (title/author block is built by hand, not generated)
    Section('abstract', 'Abstract', 800, 1,
            'overview of the problem, method and findings',
            ('research_topic', 'key_contribution', 'approach_overview', 'domain'), cites=False),
    Section('keywords', 'Keywords', 800, 1,
            'key terms and concepts',
            ('research_topic', 'algorithms', 'domain'), cites=False),

    # Main body
    Section('introduction', 'Introduction', 1500, 1,
            'motivation, background and problem statement',
            ('problem_importance', 'specific_problem', 'background_info', 'research_topic')),
    Section('related_work', 'Related Work', 800, 1,
            'prior work, previous approaches and their limitations',
            ('related_approaches', 'prior_limitations', 'comparison_baselines', 'research_topic')),
    Section('problem_formulation', 'Problem Formulation', 800, 1,              # equations here
            'formal problem definition, notation and objective function',
            ('formal_problem_def', 'specific_problem', 'objectives')),
    Section('methodology', 'Methodology', 1500, 1,
            'proposed method, model and algorithm',
            ('approach_overview', 'algorithms', 'system_workflow', 'architecture_details')),
    Section('experimental_setup', 'Experimental Setup', 800, 1,                # critical for reviewers
            'experimental setup, datasets, training details and evaluation metrics',
            ('dataset_details', 'validation_method', 'tools_used', 'comparison_baselines')),
    Section('system_architecture', 'System Architecture', 800, 1,
            'system architecture, components and data flow',
            ('architecture_details', 'system_workflow', 'approach_overview')),
    Section('results_and_discussion', 'Results and Discussion', 1500, 2,
            'experimental results, evaluation and comparison with baselines',
            ('key_results', 'quantitative_results', 'comparison_baselines', 'result_interpretation'),
            prior=('methodology', 'experimental_setup')),
    Section('limitations_and_future_scope', 'Limitations and Future Scope', 800, 2,
            'limitations, open problems and future work',
            ('current_limitations', 'future_work', 'approach_overview'),
            prior=('methodology', 'experimental_setup')),
    Section('conclusion', 'Conclusion', 800, 2,
            'summary of contributions and findings',
            ('key_contribution', 'key_results', 'research_topic'),
            prior=('abstract', 'introduction', 'methodology')),

    # Back matter
    Section('references', 'References', 0, 3, '', (), llm=False, cites=False),
)

SECTION_KEYS = tuple(s.key for s in SECTIONS)
SECTION_ORDER = {s.key: i for i, s in enumerate(SECTIONS)}
SECTIONS_BY_KEY = {s.key: s for s in SECTIONS}
STAGES = tuple(sorted({s.stage for s in SECTIONS}))

_SLUG = re.compile(r'^[a-z0-9_]+$')
assert all(_SLUG.match(k) for k in SECTION_KEYS), 'section keys must match paper_sections_key_slug'
assert len(set(SECTION_KEYS)) == len(SECTION_KEYS), 'section keys must be unique'
assert all(SECTIONS_BY_KEY[p].stage < s.stage for s in SECTIONS for p in s.prior), \
    'a section can only read sections from an earlier stage'
