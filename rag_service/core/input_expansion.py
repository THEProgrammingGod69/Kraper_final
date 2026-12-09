"""
Input expansion.

The questionnaire collects 10 merged answers (+3 optional). The section prompts
consume the finer-grained fields listed in EXPANDED_FIELDS. expand_questionnaire()
makes one LLM call that splits and reorganizes the user's answers into those
fields, then applies two deterministic guards:

- fabrication guard: drops any sentence introducing a number or a named entity
  (dataset, model, baseline, tool) the user never typed;
- loss guard: any sentence of a merged answer whose content ended up in none of
  the fields it maps to is appended verbatim to that answer's primary field, so
  splitting never silently drops the user's facts.

An empty field is the correct output when the answers don't support one.
"""

import json
import logging
import re

from tenacity import retry, retry_if_exception_type, stop_after_attempt

from .llm_client import _with_deadline, get_llm_client

logger = logging.getLogger(__name__)

# The answers the new 3-step form collects (research_type/completion_status are
# the two halves of the "work type" question).
FORM_FIELDS = [
    'domain', 'research_topic', 'research_type', 'completion_status',
    'problem_statement', 'contribution',
    'approach', 'data_and_tools', 'baselines',
    'results', 'interpretation', 'limitations_and_future',
    'formal_problem_def', 'ethical_considerations', 'special_requirements',
]

# Fields copied into the prompt as the user typed them.
PASSTHROUGH = {
    'domain': 'domain',
    'research_topic': 'research_topic',
    'research_type': 'research_type',
    'completion_status': 'completion_status',
    'contribution': 'key_contribution',
    'formal_problem_def': 'formal_problem_def',
    'ethical_considerations': 'ethical_considerations',
    'special_requirements': 'special_requirements',
}

# Fields the LLM derives, with the instruction for each. Keys are the names
# config/prompts.py reads.
EXPANDED_FIELDS = {
    'problem_importance': "From PROBLEM STATEMENT: why the problem matters in practice (the motivation part).",
    'specific_problem': "From PROBLEM STATEMENT: the exact gap or failure of current solutions.",
    'background_info': "Context a reader needs, using only concepts and prior approaches named in the answers.",
    'objectives': "3-5 goals as '-' bullets, restating what the CONTRIBUTION, PROBLEM STATEMENT and APPROACH say the work sets out to do. Targets only if the user stated them.",
    'approach_overview': "From APPROACH: the high-level idea (its 'Overview' part if labelled).",
    'system_workflow': "From APPROACH: the input-to-output steps (its 'Workflow' part if labelled), as '-' bullets.",
    'algorithms': "From APPROACH: the algorithms/techniques and the stated reasons for choosing them.",
    'architecture_details': "From APPROACH: system components and data flow, only if the user describes a built system. Otherwise empty.",
    'dataset_details': "From DATA AND TOOLS: the data, its source, size and split, exactly as stated.",
    'tools_used': "From DATA AND TOOLS: languages, frameworks, libraries, hardware.",
    'related_approaches': "From BASELINES: existing approaches the user mentions and what they said about each.",
    'comparison_baselines': "From BASELINES: only the methods the user says the work is compared against.",
    'prior_limitations': "Weaknesses of existing approaches that the user states in BASELINES or PROBLEM STATEMENT.",
    'validation_method': "How the work is (or will be) evaluated, only from what RESULTS, BASELINES and DATA AND TOOLS say: test data, metrics named, comparison setup.",
    'key_results': "From RESULTS: the headline outcome in 1-2 sentences.",
    'quantitative_results': "From RESULTS: every number the user gave, copied verbatim with its metric and method. Empty if the user gave no numbers.",
    'result_interpretation': "From INTERPRETATION: what the results mean and why they occur.",
    'comparison_analysis': "From INTERPRETATION (and RESULTS): how the work compares with the baselines and why.",
    'current_limitations': "From LIMITATIONS AND FUTURE: the limitations.",
    'future_work': "From LIMITATIONS AND FUTURE: the next steps.",
    'conclusion_summary': "2-3 sentences summarizing the CONTRIBUTION and the headline RESULTS.",
}

SYSTEM_PROMPT = """You reorganize a researcher's questionnaire answers into structured fields for an academic paper writer.
You are a careful editor, not an author: you may split, reorder, rephrase in formal academic English and briefly elaborate on what the researcher wrote, but you never add facts.
Respond with a single JSON object and nothing else."""

RULES = """RULES (strict):
1. Use ONLY information present in the answers above.
2. NEVER introduce a number, percentage, metric value, dataset name, model or baseline name, tool name, citation or person that does not appear in the answers. Copy numbers and names exactly as written.
   Never add a claim the researcher did not make (e.g. that something is faster, cheaper, more robust or better on a metric they did not compare). Only list as comparison baselines the methods they say they compared against.
3. PRESERVE DETAIL. When splitting an answer across fields, move whole sentences; do not summarize, shorten or generalize them. Every detail the researcher wrote must survive in at least one field. The same sentence may appear in two fields.
4. If a field cannot be derived from the answers, its value MUST be "" (empty string). An empty field is correct; a plausible guess is wrong.
5. Do not use numbered lists; use "-" bullets where a list is asked for.
6. Output a JSON object with exactly these keys, each mapped to a string:"""

# Which derived fields each merged answer feeds; the first is where the loss
# guard restores sentences that went missing.
SOURCE_TARGETS = {
    'problem_statement': ['specific_problem', 'problem_importance'],
    'approach': ['approach_overview', 'system_workflow', 'algorithms', 'architecture_details'],
    'data_and_tools': ['dataset_details', 'tools_used'],
    'baselines': ['comparison_baselines', 'related_approaches', 'prior_limitations'],
    'results': ['quantitative_results', 'key_results'],
    'interpretation': ['result_interpretation', 'comparison_analysis'],
    'limitations_and_future': ['current_limitations', 'future_work'],
}

# Sub-prompt labels the form pre-fills inside the Approach textarea.
APPROACH_LABELS = {
    'approach_overview': r'overview',
    'system_workflow': r'workflow[^:\n]*',
    'algorithms': r'algorithms?[^:\n]*',
}

# A source sentence counts as covered when all its numbers and at least this
# share of its content words appear in its target fields.
COVERAGE_THRESHOLD = 0.6

# Tokens the guard treats as checkable facts.
NUMBER_RE = re.compile(r'\d+(?:[.,]\d+)*')
# Name-like tokens: 2+ capitals (BERT, PhishTank, TF-IDF) or letters mixed with
# digits (ResNet50, GPT-4, T4). Ordinary capitalized words are not flagged.
NAME_RE = re.compile(r'\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b')
LIST_MARKER_RE = re.compile(r'^\s*(?:[-*•]|\d+[.)])\s*')


class ExpansionError(Exception):
    pass


# Wall-clock budget for the whole LLM expansion (retries included). Past it,
# expand_questionnaire() falls back to direct_expansion() so the Review step
# and the generation run never wait on a slow provider for long.
EXPANSION_BUDGET = 50.0


def _source_text(answers):
    return '\n'.join(str(answers.get(k) or '') for k in FORM_FIELDS)


def _is_name_like(token):
    uppers = sum(c.isupper() for c in token)
    has_digit = any(c.isdigit() for c in token)
    has_alpha = any(c.isalpha() for c in token)
    return uppers >= 2 or (has_digit and has_alpha)


def _unsupported_tokens(sentence, source_lower, source_numbers):
    """Numbers and name-like tokens in `sentence` that the user never typed."""
    body = LIST_MARKER_RE.sub('', sentence)
    bad = []
    for num in NUMBER_RE.findall(body):
        if num.replace(',', '') not in source_numbers:
            bad.append(num)
    for token in NAME_RE.findall(body):
        if _is_name_like(token) and not NUMBER_RE.fullmatch(token) and token.lower() not in source_lower:
            bad.append(token)
    return bad


def guard_against_fabrication(expanded, answers):
    """
    Drop every sentence that contains a number or name-like token absent from
    the user's answers. Returns (cleaned_fields, removed) where `removed` lists
    what was dropped and why, for logging/review.
    """
    source = _source_text(answers)
    source_lower = source.lower()
    source_numbers = {n.replace(',', '') for n in NUMBER_RE.findall(source)}

    cleaned, removed = {}, []
    for key, text in expanded.items():
        kept_lines = []
        for line in text.split('\n'):
            sentences = re.split(r'(?<=[.!?])\s+', line)
            kept = []
            for sentence in sentences:
                bad = _unsupported_tokens(sentence, source_lower, source_numbers)
                if bad:
                    removed.append({'field': key, 'sentence': sentence.strip(), 'unsupported': bad})
                else:
                    kept.append(sentence)
            kept_line = ' '.join(kept).strip()
            if kept_line and not LIST_MARKER_RE.fullmatch(kept_line):
                kept_lines.append(kept_line)
        cleaned[key] = '\n'.join(kept_lines).strip()
    return cleaned, removed


def split_labelled_approach(text):
    """
    Split the Approach answer on the form's sub-prompt labels
    ("Overview:", "Workflow ...:", "Algorithms ...:"). Returns {field: text}
    for each labelled part that has content; {} if the user removed the labels.
    """
    label_re = re.compile(
        r'^\s*(?P<label>' + '|'.join(f'(?P<{k}>{p})' for k, p in APPROACH_LABELS.items()) + r')\s*:\s*',
        re.I | re.M,
    )
    matches = list(label_re.finditer(text or ''))
    parts = {}
    for i, m in enumerate(matches):
        field = next(k for k in APPROACH_LABELS if m.group(k))
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        if body:
            parts[field] = body
    return parts


def _content_words(text):
    return {w for w in re.findall(r'[a-z0-9]+(?:[.\-][a-z0-9]+)*', text.lower()) if len(w) >= 4 or any(c.isdigit() for c in w)}


def guard_against_loss(fields, answers):
    """
    For each merged answer, re-add (verbatim, to its primary field) every
    sentence whose numbers or most of whose content words appear in none of
    the fields it maps to. Returns (fields, restored).
    """
    fields = dict(fields)
    restored = []
    for source, targets in SOURCE_TARGETS.items():
        text = (answers.get(source) or '').strip()
        if not text:
            continue
        for sentence in re.split(r'(?<=[.!?])\s+|\n+', text):
            sentence = sentence.strip()
            words = _content_words(sentence)
            if not words or re.fullmatch(r'[^.!?:\n]{1,40}:', sentence):
                continue  # blank line or a bare sub-prompt label ("Workflow (input → output):")
            covered_text = ' '.join(fields.get(t, '') for t in targets)
            covered_words = _content_words(covered_text)
            numbers = [n.replace(',', '') for n in NUMBER_RE.findall(LIST_MARKER_RE.sub('', sentence))]
            numbers_ok = all(n in covered_text.replace(',', '') for n in numbers)
            share = len(words & covered_words) / len(words)
            if numbers_ok and share >= COVERAGE_THRESHOLD:
                continue
            primary = targets[0]
            fields[primary] = f"{fields.get(primary, '')}\n{sentence}".strip()
            restored.append({'field': primary, 'sentence': sentence, 'from': source})
    return fields, restored


def _build_user_prompt(answers):
    def a(key):
        return (answers.get(key) or '').strip() or '(not answered)'

    field_spec = '\n'.join(f'- "{k}": {desc}' for k, desc in EXPANDED_FIELDS.items())
    return f"""RESEARCHER'S ANSWERS
TOPIC: {a('research_topic')}
DOMAIN: {a('domain')}
RESEARCH TYPE: {a('research_type')}
COMPLETION STATUS: {a('completion_status')}
PROBLEM STATEMENT: {a('problem_statement')}
CONTRIBUTION: {a('contribution')}
APPROACH: {a('approach')}
DATA AND TOOLS: {a('data_and_tools')}
BASELINES: {a('baselines')}
RESULTS: {a('results')}
INTERPRETATION: {a('interpretation')}
LIMITATIONS AND FUTURE: {a('limitations_and_future')}

{RULES}
{field_spec}
"""


def _parse_json_object(text):
    text = re.sub(r'```(?:json)?', '', text or '').strip()
    start, end = text.find('{'), text.rfind('}')
    if start == -1 or end <= start:
        raise ExpansionError('LLM did not return a JSON object')
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ExpansionError(f'LLM returned invalid JSON: {e}') from e
    if not isinstance(data, dict):
        raise ExpansionError('LLM JSON is not an object')
    return data


@retry(stop=stop_after_attempt(2), retry=retry_if_exception_type(ExpansionError), reraise=True)
def _call_llm(answers):
    raw = get_llm_client().generate(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=_build_user_prompt(answers),
        max_tokens=3000,
        temperature=0.1,
        # Interactive (the Review step waits on it): fail fast rather than hang;
        # EXPANSION_BUDGET caps the total.
        deadline=40.0,
        attempts=2,
    )
    return _parse_json_object(raw)


def direct_expansion(answers):
    """
    The brief without an LLM: every answer sentence goes verbatim to the
    primary field of the answer it came from (the loss guard does exactly
    that when it starts from empty fields), plus the labelled Approach parts
    and a summary built from the contribution and results. Less polished than
    the model's split, but complete, instant and never fabricated.
    """
    fields = {key: '' for key in EXPANDED_FIELDS}
    fields.update(split_labelled_approach(answers.get('approach') or ''))
    fields, _ = guard_against_loss(fields, answers)
    # Secondary fields the section prompts lean on; the rules allow the same
    # sentence in two fields, so mirror the whole answer rather than leave gaps.
    mirrors = (('key_results', 'results'), ('result_interpretation', 'interpretation'),
               ('comparison_analysis', 'interpretation'), ('problem_importance', 'problem_statement'),
               ('related_approaches', 'baselines'), ('future_work', 'limitations_and_future'))
    for key, source in mirrors:
        if not fields.get(key):
            fields[key] = (answers.get(source) or '').strip()
    if not fields.get('objectives') and (answers.get('contribution') or '').strip():
        fields['objectives'] = f"- {answers['contribution'].strip()}"
    summary = ' '.join(s for s in ((answers.get('contribution') or '').strip(),
                                   (answers.get('results') or '').strip()) if s)
    fields['conclusion_summary'] = fields.get('conclusion_summary') or summary
    return fields


def expand_questionnaire(answers, fallback=True):
    """
    Map the new form's answers onto the fields the section prompts consume.

    Returns {"fields": {<EXPANDED_FIELDS>: str}, "removed": [...], "restored": [...],
    "degraded": bool}. `fields` holds only derived fields; merge_for_generation()
    adds the pass-through ones. With `fallback`, a failed or timed-out LLM call
    returns direct_expansion() (degraded=True) instead of raising, so a slow
    provider can never block the Review step or a generation run.
    """
    try:
        data = _with_deadline(lambda: _call_llm(answers), EXPANSION_BUDGET) if fallback else _call_llm(answers)
    except Exception as e:
        if not fallback:
            raise
        logger.warning("Expansion LLM call failed (%s); using the direct mapping instead", e)
        return {'fields': direct_expansion(answers), 'removed': [], 'restored': [], 'degraded': True,
                'reason': str(e)[:300]}

    expanded = {}
    for key in EXPANDED_FIELDS:
        value = data.get(key, '')
        if isinstance(value, list):
            value = '\n'.join(f'- {v}' for v in value)
        expanded[key] = value.strip() if isinstance(value, str) else ''

    # The user's own labelled Approach parts beat the model's paraphrase.
    expanded.update(split_labelled_approach(answers.get('approach') or ''))

    cleaned, removed = guard_against_fabrication(expanded, answers)
    for r in removed:
        logger.warning("Expansion guard dropped from %s (unsupported %s): %s", r['field'], r['unsupported'], r['sentence'])
    cleaned, restored = guard_against_loss(cleaned, answers)
    for r in restored:
        logger.info("Expansion guard restored to %s (missing from %s): %s", r['field'], r['from'], r['sentence'])
    logger.info(
        "Expanded questionnaire: %d/%d fields filled, %d sentence(s) dropped, %d restored",
        sum(1 for v in cleaned.values() if v), len(cleaned), len(removed), len(restored),
    )
    return {'fields': cleaned, 'removed': removed, 'restored': restored, 'degraded': False}


def is_new_format(payload):
    """True for the 3-step form; False for the legacy 29-field payload."""
    return any(k in payload for k in ('problem_statement', 'approach', 'data_and_tools', 'limitations_and_future'))


def merge_for_generation(answers, expanded_fields):
    """The flat questionnaire dict build_generation_prompt() reads."""
    merged = {'authors': answers.get('authors', [])}
    for src, dst in PASSTHROUGH.items():
        merged[dst] = answers.get(src, '')
    for key in EXPANDED_FIELDS:
        merged[key] = (expanded_fields or {}).get(key, '')
    return merged
