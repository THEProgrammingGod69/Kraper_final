"""
Offline stand-in for the LLM (LLM_PROVIDER=mock / DEPLAG_PROVIDER=mock).

Lets the whole dual-model pipeline run with no API key: for demos, CI, and
for testing Model II end to end. It is deliberately simple and recognises the
three prompt shapes the service sends:

  * questionnaire expansion  -> a JSON object built only from the user's answers
  * section generation       -> templated prose from the research data, plus ONE
                                sentence lifted verbatim from the first retrieved
                                excerpt (uncited), so the originality checker has
                                something real to find and Model II to fix
  * rewrite (Model II)       -> {"rewrites": [...]} produced by a rule-based
                                paraphraser (synonyms + clause reordering)

Nothing here is used when a real provider is configured.
"""

import json
import random
import re
import time

from core.llm_client import LLMResult

_FIELD_LINE = re.compile(r'^([A-Z][A-Za-z &]+):\s*(.*)$', re.M)

SYNONYMS = {
    'approach': 'method', 'method': 'technique', 'methods': 'techniques', 'model': 'framework',
    'models': 'frameworks', 'propose': 'introduce', 'proposed': 'presented', 'show': 'demonstrate',
    'shows': 'demonstrates', 'shown': 'demonstrated', 'use': 'employ', 'used': 'employed', 'using': 'employing',
    'uses': 'employs', 'important': 'significant', 'large': 'substantial', 'small': 'limited', 'improve': 'enhance',
    'improves': 'enhances', 'improved': 'enhanced', 'problem': 'challenge', 'problems': 'challenges',
    'result': 'outcome', 'results': 'findings', 'data': 'observations', 'task': 'objective', 'tasks': 'objectives',
    'performance': 'effectiveness', 'achieve': 'attain', 'achieves': 'attains', 'achieved': 'attained',
    'different': 'distinct', 'various': 'several', 'many': 'numerous', 'often': 'frequently', 'however': 'nevertheless',
    'also': 'additionally', 'because': 'since', 'obtain': 'acquire', 'obtained': 'acquired', 'learn': 'acquire',
    'learning': 'training', 'simple': 'straightforward', 'build': 'construct', 'built': 'constructed',
    'consider': 'examine', 'considered': 'examined', 'describe': 'outline', 'described': 'outlined',
    'present': 'report', 'presents': 'reports', 'new': 'novel', 'help': 'assist', 'helps': 'assists',
    'allows': 'enables', 'allow': 'enable', 'require': 'demand', 'requires': 'demands', 'typically': 'usually',
    'main': 'principal', 'key': 'central', 'significantly': 'markedly', 'effective': 'efficient',
    'compute': 'calculate', 'computed': 'calculated', 'words': 'tokens', 'word': 'token', 'text': 'prose',
    'sentence': 'statement', 'sentences': 'statements', 'paper': 'study', 'work': 'research', 'train': 'fit',
    'trained': 'fitted', 'each': 'every', 'given': 'specified', 'based': 'grounded', 'known': 'recognised',
    'example': 'instance', 'examples': 'instances', 'way': 'manner', 'ways': 'manners', 'first': 'initial',
    'information': 'knowledge', 'standard': 'conventional', 'recent': 'contemporary', 'previous': 'prior',
    'number': 'count', 'function': 'mapping', 'represent': 'encode', 'represents': 'encodes',
    'representation': 'encoding', 'representations': 'encodings', 'generate': 'produce', 'generated': 'produced',
    'between': 'among', 'into': 'within', 'over': 'across', 'about': 'regarding', 'very': 'highly',
    'produces': 'emits', 'produce': 'emit', 'produced': 'emitted', 'symbol': 'token', 'symbols': 'tokens',
    'special': 'dedicated', 'list': 'sequence', 'vectors': 'embeddings', 'vector': 'embedding', 'time': 'step',
    'until': 'till', 'given': 'provided', 'total': 'overall', 'steps': 'iterations', 'hours': 'hrs',
    'break': 'split', 'arbitrary': 'any', 'processing': 'handling', 'decoder': 'decoding network',
    'encoder': 'encoding network', 'input': 'source', 'output': 'target', 'sequence': 'series', 'layer': 'stage',
    'layers': 'stages', 'trained': 'optimised', 'training': 'optimisation', 'quality': 'fidelity',
    'languages': 'tongues', 'language': 'tongue', 'translation': 'rendering', 'little': 'scarce', 'one': 'a single',
    'the': 'the', 'is': 'is', 'are': 'are', 'section': 'part', 'discusses': 'covers', 'base': 'baseline',
    'collapses': 'degrades sharply', 'parallel': 'aligned', 'attention': 'attention', 'neural': 'neural',
}


def _fields(prompt):
    return {k.strip().lower(): v.strip() for k, v in _FIELD_LINE.findall(prompt)}


def _usable(value):
    return value and value.lower() not in ('not provided', '(not answered)')


def _sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+', text or '') if len(s.split()) >= 4]


def _match_case(word, repl):
    if word.isupper():
        return repl.upper()
    if word[:1].isupper():
        return repl[:1].upper() + repl[1:]
    return repl


def paraphrase(sentence, seed=0):
    """Rule-based paraphrase that keeps [n] markers, numbers and $math$ intact."""
    rng = random.Random(seed)
    protected = re.findall(r'\[[\d,\s–-]+\]|\$[^$]+\$', sentence)
    masked = sentence
    for i, p in enumerate(protected):
        masked = masked.replace(p, f'\u0000{i}\u0000', 1)

    def swap(m):
        w = m.group(0)
        repl = SYNONYMS.get(w.lower())
        if repl and rng.random() < 0.85:
            return _match_case(w, repl)
        return w

    out = re.sub(r"[A-Za-z]+", swap, masked)
    # Rotate clauses around the first comma that splits the sentence evenly.
    parts = [p.strip() for p in re.split(r',\s+', out.rstrip('.'))]
    if len(parts) >= 2 and rng.random() < 0.8:
        k = len(parts) // 2
        head, tail = ', '.join(parts[k:]), ', '.join(parts[:k])
        out = head[:1].upper() + head[1:] + ', ' + tail[:1].lower() + tail[1:] + '.'
    # Move a leading "In/For/With ... ," clause to the end.
    m = re.match(r'^((?:In|For|With|Using|Employing|On|To|By|Within|Across)\b[^,]{3,80}),\s*(.+?)([.!?])?$', out)
    if m and rng.random() < 0.9:
        body = m.group(2)
        out = body[:1].upper() + body[1:] + ' ' + m.group(1)[:1].lower() + m.group(1)[1:] + (m.group(3) or '.')
    elif rng.random() < 0.5 and ', ' in out:
        a, b = out.split(', ', 1)
        if len(a.split()) > 3 and len(b.split()) > 3:
            b = b.rstrip('.')
            out = b[:1].upper() + b[1:] + ', and ' + a[:1].lower() + a[1:] + '.'
    for i, p in enumerate(protected):
        out = out.replace(f'\u0000{i}\u0000', p)
    return out


class MockLLMClient:
    provider = 'mock'

    def __init__(self, role='generator'):
        self.role = role
        self.model_name = 'kraper-mock-generator' if role == 'generator' else 'kraper-mock-rewriter'

    def get_provider_info(self):
        return {'provider': 'mock', 'model': self.model_name, 'base_url': 'mock://local', 'role': self.role}

    def probe(self):
        return {'provider': 'mock', 'model': self.model_name, 'ok': True, 'error': None, 'ms': 0}

    def generate(self, system_prompt, user_prompt, max_tokens=1000, temperature=0.3):
        return self.complete(system_prompt, user_prompt, max_tokens, temperature).text

    def complete(self, system_prompt, user_prompt, max_tokens=1000, temperature=0.3):
        time.sleep(0.15)  # feel like a network call in the UI
        if 'PASSAGE TO REWRITE' in user_prompt:
            text = self._rewrite(user_prompt)
        elif "RESEARCHER'S ANSWERS" in user_prompt:
            text = self._expand(user_prompt)
        elif 'You are writing the **' in user_prompt:
            text = self._section(user_prompt)
        else:
            text = 'This is an offline demo response. Configure an LLM provider for real output.'
        words = len(user_prompt.split())
        return LLMResult(text=text, prompt_tokens=words, completion_tokens=len(text.split()))

    # -------------------------------------------------------------- expansion

    def _expand(self, prompt):
        f = _fields(prompt)
        get = lambda k: f.get(k, '') if _usable(f.get(k, '')) else ''
        problem, contribution = get('problem statement'), get('contribution')
        approach, data = get('approach'), get('data and tools')
        baselines, results = get('baselines'), get('results')
        interp, limits = get('interpretation'), get('limitations and future')
        first = lambda t: (_sentences(t) or [t])[0] if t else ''
        rest = lambda t: ' '.join(_sentences(t)[1:]) or t
        return json.dumps({
            'problem_importance': first(problem), 'specific_problem': rest(problem),
            'background_info': first(problem), 'objectives': contribution,
            'approach_overview': first(approach), 'system_workflow': rest(approach), 'algorithms': approach,
            'architecture_details': approach, 'dataset_details': data, 'tools_used': data,
            'related_approaches': baselines, 'comparison_baselines': baselines, 'prior_limitations': '',
            'validation_method': '', 'key_results': first(results), 'quantitative_results': results,
            'result_interpretation': interp, 'comparison_analysis': interp,
            'current_limitations': first(limits), 'future_work': rest(limits), 'conclusion_summary': contribution,
        })

    # ------------------------------------------------------------- sections

    def _section(self, prompt):
        section = re.search(r'You are writing the \*\*(.+?)\*\*', prompt).group(1)
        f = _fields(prompt)
        v = lambda k, d='': f.get(k) if _usable(f.get(k)) else d
        topic = v('topic', 'the proposed system')
        domain = v('domain', 'the target domain')
        allowed = re.findall(r'\[(\d+)\]', (re.search(r'only sources you may cite are (.+?)\. ', prompt) or [None, ''])[1] or '')

        excerpt = re.search(r'\[(\d+)\] Excerpt from "[^"]*", p\. [^:]*:\n(.+?)(?:\n\n---|\Z)', prompt, re.S)
        lifted = ''
        if excerpt:
            candidates = [s for s in _sentences(re.sub(r'\s+', ' ', excerpt.group(2)))
                          if 12 <= len(s.split()) <= 40 and not re.search(r'[\[\]{}=]|\d{4}', s)]
            if candidates:
                lifted = candidates[len(candidates) // 2]
        cite = f' [{allowed[0]}]' if allowed else ''

        if section == 'Keywords':
            return ', '.join(dict.fromkeys(w for w in re.findall(r'[A-Za-z][A-Za-z-]{3,}', f'{topic} {domain}')
                                           if w.lower() not in ('with', 'using', 'from', 'that', 'this'))) or topic

        paragraphs = {
            'Abstract': [
                f"This paper addresses {topic.rstrip('.')} within {domain}.",
                f"{v('specific problem', v('problem importance', 'The problem remains open in current practice.'))}",
                f"The contribution is summarised as follows: {v('key contribution', 'a new method is developed').rstrip('.')}.",
                f"{v('approach overview', '')}",
                f"{v('key results', '')}",
            ],
            'Introduction': [
                f"{v('background', f'Research in {domain} has grown rapidly.')}",
                f"{v('problem importance', '')} {v('specific problem', '')}",
                f"Prior studies have explored related directions{cite}.",
                lifted,
                f"The main contribution of this work is {v('key contribution', 'a new method').rstrip('.').lower()}.",
                "The remainder of the paper is organised into related work, methodology, results and conclusions.",
            ],
            'Related Work': [
                f"{v('related approaches', 'Several families of methods have been proposed.')}{cite}",
                lifted,
                f"Their limitations motivate the present study: {v('prior limitations', 'they do not transfer well').rstrip('.')}.",
            ],
            'Methodology': [
                f"{v('approach overview', 'The method proceeds in stages.')}",
                f"{v('system workflow', '')}",
                f"{v('algorithms', '')}",
                lifted,
                "Design choices are justified by the constraints of the target setting.",
            ],
        }
        body = paragraphs.get(section) or [
            f"This section discusses {section.lower()} for {topic.rstrip('.')}.",
            f"{v('approach overview', '')}",
            lifted if section in ('Problem Formulation', 'Experimental Setup') else '',
            f"{v('quantitative results', '') if section.startswith('Results') else ''}",
            f"{v('result interpretation', '') if section.startswith('Results') else ''}",
            f"{v('current limitations', '') if section.startswith('Limitations') else ''}",
            f"{v('future work', '') if section.startswith('Limitations') else ''}",
            f"{v('conclusion summary', '') if section == 'Conclusion' else ''}",
        ]
        text = ' '.join(p.strip() for p in body if p and p.strip())
        return re.sub(r'\s+', ' ', text).strip()

    # -------------------------------------------------------------- rewrite

    def _rewrite(self, prompt):
        passage = re.search(r'PASSAGE TO REWRITE:\s*<<<(.+?)>>>', prompt, re.S).group(1).strip()
        return json.dumps({'rewrites': [paraphrase(passage, seed) for seed in (1, 2, 3)]})
