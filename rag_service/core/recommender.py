"""
Idea check (the recommender): is a project topic worth doing, and does
similar work already exist?

Evidence first, opinion second:

  1. Similar work. OpenAlex works are searched with the title and with the
     description's key terms (Crossref when OpenAlex is unavailable). Every
     candidate is scored by MiniLM cosine between the idea (title +
     description) and the work (title + abstract), the embedder the RAG
     pipeline already loads. The closest score sets the measured NOVELTY.
  2. Topic activity. OpenAlex counts works matching the title's key terms per
     publication year: how much is being published, and whether it is growing.
  3. Assessment. The LLM reads the idea and the closest works and scores only
     what it can judge from them: feasibility, impact and clarity (0-10), with
     strengths, risks and ways to stand apart. It is never asked about novelty,
     which is measured, not guessed.

The overall score weights novelty 30%, impact 25%, feasibility 25%, clarity
10% and field activity 10%. Without an assessment (LLM unavailable) only the
measured parts count and the result says so.
"""

import logging
import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from core import citations
from core.citations import CROSSREF, DOI_ORG, OPENALEX
from core.figures.planner import parse_json
from core.llm_client import get_llm_client

logger = logging.getLogger(__name__)

SIMILAR_SHOWN = 8
CANDIDATES_PER_QUERY = 25
# Works scored by similarity: each costs ~70 tokens of MiniLM, which adds up on
# Render's 0.1 CPU. The title query's results come first, so the cut keeps them.
SIMILAR_EMBEDDED = 24
ABSTRACT_CHARS = 240
ACTIVITY_YEARS = 6
WEIGHTS = {'novelty': 0.30, 'impact': 0.25, 'feasibility': 0.25, 'clarity': 0.10, 'activity': 0.10}

# MiniLM cosine of idea (title + description) to work (title + abstract).
# Measured: the same project described in other words scores 0.80-0.90; the
# same task with another method 0.65-0.78; the same field 0.45-0.65.
TIERS = [
    (0.82, 'near_duplicate', 'Very similar work already exists'),
    (0.70, 'close', 'Closely related work exists'),
    (0.55, 'related', 'Related work exists, but nothing very close'),
    (-1.0, 'novel', 'No close match found'),
]
NOVELTY_FLOOR, NOVELTY_CEIL = 0.50, 0.92     # cosine at which novelty is 10 / 0

_STOP = frozenset('''a an and are as at be by for from has have in into is it its of on or that the this to with
we our us using use used based new novel approach method methods system project paper study propose proposed will
can which their these those than also such via towards toward through about between more most very'''.split())

SYSTEM_PROMPT = ('You are a senior research advisor. You judge a student research idea against the existing work '
                 'you are shown. You are honest and specific. Return JSON only.')


def key_terms(text, n=8):
    words = [w for w in re.findall(r'[a-zA-Z][a-zA-Z0-9-]{2,}', (text or '').lower()) if w not in _STOP]
    return [w for w, _ in Counter(words).most_common(n)]


def _openalex_works(query):
    data = citations._get_json(f'{OPENALEX}/works', {
        'search': query, 'per_page': CANDIDATES_PER_QUERY,
        'filter': 'type:article|conference-paper|preprint|review|book-chapter|dissertation',
        'select': 'id,doi,display_name,publication_year,primary_location,abstract_inverted_index,cited_by_count',
    }) or {}
    out = []
    for w in data.get('results', []):
        loc = w.get('primary_location') or {}
        doi = citations._bare_doi(w.get('doi')) if w.get('doi') else None
        out.append({
            'id': w['id'],
            'title': citations._clean_text(w.get('display_name') or ''),
            'abstract': citations._abstract_from_index(w.get('abstract_inverted_index')) or '',
            'year': w.get('publication_year'),
            'venue': ((loc.get('source') or {}).get('display_name')),
            'cited_by': w.get('cited_by_count'),
            'url': f'{DOI_ORG}/{doi}' if doi else (loc.get('landing_page_url') or w['id']),
            'source': 'OpenAlex',
        })
    return out


def _crossref_works(query):
    data = citations._get_json(f'{CROSSREF}/works', {'query.bibliographic': query, 'rows': CANDIDATES_PER_QUERY}) or {}
    out = []
    for m in (data.get('message') or {}).get('items', []):
        w = citations.work_from_crossref(m)
        if not w.title:
            continue
        out.append({'id': w.doi or w.title, 'title': w.title, 'abstract': w.abstract or '', 'year': w.year,
                    'venue': w.venue, 'cited_by': w.cited_by,
                    'url': f'{DOI_ORG}/{w.doi}' if w.doi else None, 'source': 'Crossref'})
    return out


def search_similar(title, description):
    """Candidate works for the idea from two queries, de-duplicated. (works, sources status)."""
    queries = [title]
    terms = key_terms(description, 6)
    if terms:
        queries.append(' '.join(terms))
    works, status = {}, {}
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        results = list(pool.map(lambda q: _safe(_openalex_works, q), queries))
    for (found, err) in results:
        status['openalex'] = 'ok' if found or status.get('openalex') == 'ok' else (err or 'empty')
        for w in found:
            works.setdefault(citations.norm_title(w['title']), w)
    if not works:
        found, err = _safe(_crossref_works, title)
        status['crossref'] = 'ok' if found else (err or 'empty')
        for w in found:
            works.setdefault(citations.norm_title(w['title']), w)
    return [w for w in works.values() if w['title']], status


def _safe(fn, *args):
    try:
        return fn(*args), None
    except Exception as e:      # includes citations.Unavailable
        logger.warning("%s failed: %s", fn.__name__, e)
        return [], str(e)[:160]


def field_activity(query):
    """Works on the topic per year (last ACTIVITY_YEARS full years), or None."""
    this_year = date.today().year
    try:
        data = citations._get_json(f'{OPENALEX}/works', {
            'search': query, 'group_by': 'publication_year',
            'filter': f'publication_year:{this_year - ACTIVITY_YEARS}-{this_year - 1}',
        }) or {}
    except Exception as e:
        logger.warning("Field activity for %r failed: %s", query, e)
        return None
    counts = {int(g['key']): g['count'] for g in data.get('group_by', []) if str(g.get('key', '')).isdigit()}
    years = list(range(this_year - ACTIVITY_YEARS, this_year))
    series = [{'year': y, 'works': counts.get(y, 0)} for y in years]
    recent = sum(s['works'] for s in series[-2:])
    earlier = sum(s['works'] for s in series[-4:-2])
    growth = (recent / earlier - 1.0) if earlier else None
    total = sum(s['works'] for s in series)
    # log scale: ~10 works a year is a niche (2-3), ~1000 a busy field (7-8)
    score = max(0.0, min(10.0, 2.5 * math.log10(1 + total / ACTIVITY_YEARS) + (1.0 if (growth or 0) > 0.15 else 0.0)))
    return {'series': series, 'total': total, 'growth': None if growth is None else round(growth, 3),
            'score': round(score, 1)}


def novelty_from(similarity):
    if similarity is None:
        return 10.0
    return round(max(0.0, min(10.0, 10.0 * (NOVELTY_CEIL - similarity) / (NOVELTY_CEIL - NOVELTY_FLOOR))), 1)


def tier_for(similarity):
    for floor, key, label in TIERS:
        if (similarity if similarity is not None else -1.0) >= floor:
            return key, label
    return TIERS[-1][1], TIERS[-1][2]


def _score(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(10.0, v)), 1) if math.isfinite(v) else None


def _strings(value, limit=4):
    items = value if isinstance(value, list) else []
    out = [re.sub(r'\s+', ' ', str(x)).strip()[:220] for x in items if str(x).strip()]
    return out[:limit]


def assess(title, domain, description, similar):
    """The LLM's judgement of feasibility, impact and clarity, or None."""
    closest = '\n'.join(f'{i}. "{w["title"]}" ({w["year"] or "n.d."}), similarity {w["similarity"]:.2f}'
                        for i, w in enumerate(similar[:6], 1)) or '(no similar work was found)'
    prompt = f"""IDEA CHECK
Title: {title}
Domain: {domain or 'not given'}
Description: {description}

Closest existing work found by a literature search (similarity 0-1 to the idea):
{closest}

Judge the idea as a student research project. Score 0-10:
- feasibility: can a student team realistically build and evaluate it (data, compute, time)?
- impact: would a good result matter to the field or to users?
- clarity: is the problem and the approach clearly defined?
Do not score novelty; it is measured separately from the list above.

Return JSON only:
{{"feasibility": 0, "impact": 0, "clarity": 0,
  "summary": "<two sentences on whether it is worth doing and why>",
  "strengths": ["<specific strength>", "..."],
  "risks": ["<specific risk>", "..."],
  "differentiate": ["<concrete way to stand apart from the closest work>", "..."]}}"""
    try:
        text = get_llm_client().complete(SYSTEM_PROMPT, prompt, max_tokens=700, temperature=0.2).text
        data = parse_json(text)
    except Exception as e:
        logger.warning("Idea assessment failed: %s", e)
        return None
    if not isinstance(data, dict):
        return None
    out = {k: _score(data.get(k)) for k in ('feasibility', 'impact', 'clarity')}
    if any(v is None for v in out.values()):
        return None
    out.update(summary=re.sub(r'\s+', ' ', str(data.get('summary') or '')).strip()[:500],
               strengths=_strings(data.get('strengths')), risks=_strings(data.get('risks')),
               differentiate=_strings(data.get('differentiate')))
    return out


def verdict_for(overall):
    if overall >= 7.0:
        return 'worth_doing', 'Worth doing'
    if overall >= 5.0:
        return 'refine', 'Worth doing with a sharper angle'
    return 'reconsider', 'Reconsider or reframe it'


def analyze(title, description, domain='', relevance=None):
    """
    The full idea check. relevance(query, texts) -> cosine similarities (the RAG
    pipeline's embedder). Returns a JSON-serialisable dict.
    """
    title = re.sub(r'\s+', ' ', title or '').strip()
    description = re.sub(r'\s+', ' ', description or '').strip()
    domain = re.sub(r'\s+', ' ', domain or '').strip()
    idea = f'{title}. {description}'

    with ThreadPoolExecutor(max_workers=2) as pool:
        similar_f = pool.submit(search_similar, title, description)
        activity_f = pool.submit(field_activity, ' '.join(key_terms(title, 4)) or domain or title)
        works, sources = similar_f.result()
        activity = activity_f.result()

    works = works[:SIMILAR_EMBEDDED]
    if works and relevance:
        sims = relevance(idea, [f'{w["title"]}. {w["abstract"][:ABSTRACT_CHARS]}' for w in works])
        for w, s in zip(works, sims):
            w['similarity'] = round(float(s), 3)
        works.sort(key=lambda w: -w['similarity'])
    else:
        for w in works:
            w['similarity'] = None
    similar = [{k: w[k] for k in ('title', 'year', 'venue', 'cited_by', 'url', 'similarity', 'source')}
               | {'abstract': w['abstract'][:280]} for w in works[:SIMILAR_SHOWN]]
    top = similar[0]['similarity'] if similar and similar[0]['similarity'] is not None else None
    tier, tier_label = tier_for(top)
    close = sum(1 for w in works if (w.get('similarity') or 0) >= TIERS[1][0])

    assessment = assess(title, domain, description, [w for w in similar if w['similarity'] is not None])
    scores = {'novelty': novelty_from(top), 'activity': activity['score'] if activity else None}
    if assessment:
        scores.update({k: assessment[k] for k in ('feasibility', 'impact', 'clarity')})
    used = {k: v for k, v in scores.items() if v is not None}
    weight = sum(WEIGHTS[k] for k in used)
    overall = round(sum(WEIGHTS[k] * v for k, v in used.items()) / weight, 1) if weight else 0.0
    verdict, verdict_label = verdict_for(overall)

    return {
        'title': title, 'domain': domain,
        'overall': overall, 'verdict': verdict, 'verdict_label': verdict_label,
        'scores': scores, 'weights': WEIGHTS,
        'novelty': {'tier': tier, 'label': tier_label, 'closest_similarity': top,
                    'close_matches': close, 'candidates_checked': len(works)},
        'similar': similar,
        'activity': activity,
        'assessment': assessment,
        'sources': sources,
        'notes': [] if assessment else ['The written assessment is unavailable right now; the score uses the '
                                         'measured novelty and field activity only.'],
    }
