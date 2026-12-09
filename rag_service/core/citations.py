"""
Real references instead of generated ones.

The LLM never writes a reference list. It only sees a numbered list of real,
citable sources and may cite them as [n]. After generation this module:
  1. reconciles the [n] markers in the text against what each section was
     actually shown (strips the rest, renumbers in order of first citation);
  2. turns every cited source into an IEEE reference with an honest provenance.

Where citable sources come from, in priority order:
  a. faiss_corpus - PDFs whose chunks were retrieved for this paper. Their
     bibliographic data is resolved once, offline, into
     data/pdfs/corpus_references.json (`python core/citations.py build-corpus`):
     identifier printed in the PDF (DOI / arXiv id) first, else an exact-title
     match on OpenAlex, else on Crossref. Every match is checked against the
     title verified from the PDF itself.
  b. openalex     - works found by searching OpenAlex for the paper's topic.
  c. crossref     - the same search on Crossref, when OpenAlex returns nothing.
Literature (b, c) is only offered to the model once its DOI resolves at doi.org,
so anything the model can cite is real. A reference is is_verified only when
its DOI resolved.

External lookups are throttled per host, retried on short 429s/5xx/timeouts
and cached in memory. Crossref gets CONTACT_EMAIL as the User-Agent mailto (its
polite pool). OpenAlex now meters by budget: without OPENALEX_API_KEY a request
draws on a small daily budget shared by everyone on the same IP (on Render,
other tenants), so set the key in production. When a host answers 429 with a
long Retry-After it is marked unavailable until then and lookups fall back to
Crossref/DataCite instead of retrying.
"""

import difflib
import html
import json
import math
import logging
import re
import sys
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

sys.path.append(str(Path(__file__).parent.parent))

from config.sections import SECTIONS  # noqa: E402
from config.settings import settings  # noqa: E402
from core.throttle import Throttle  # noqa: E402

logger = logging.getLogger(__name__)

CORPUS_REFERENCES_FILE = settings.PDF_DIRECTORY / 'corpus_references.json'

# OpenAlex/Crossref works offered per paper. Six gave papers of four references
# when the corpus has little on the topic; an IEEE paper of this length cites 15-25.
LITERATURE_LIMIT = 16
LITERATURE_PER_QUERY = 25
# Cosine similarity (MiniLM) between the topic and a work's title + abstract.
# Measured: on-topic results 0.67-0.90; "attention-deficit/hyperactivity" for
# an attention-in-NMT topic 0.27, a SARS-CoV-2 paper 0.43, a book review 0.47.
MIN_LITERATURE_SIMILARITY = 0.55
RELEVANCE_CHARS = 220           # of each candidate's abstract embedded (Render has 0.15 CPU)
ABSTRACT_CHARS = 320            # of each work's abstract shown to the model (16 works per prompt)
_QUERY_STOP = frozenset('''a an and are as at be by for from has have in into is it its of on or that the this to
with we our using use used based via towards toward new novel approach method study paper system model'''.split())
TITLE_MATCH = 0.97              # difflib ratio for "same title" (0.93 let "A Neural Probabilistic
                                # Language Model" match Bengio & Schwenk's "...Language Models")
CACHE_TTL = 24 * 3600
MAX_AUTHORS = 6                 # IEEE: more than six -> first author et al.

OPENALEX = 'https://api.openalex.org'
CROSSREF = 'https://api.crossref.org'
DATACITE = 'https://api.datacite.org'
DOI_ORG = 'https://doi.org'

# Per-host spacing between requests (OpenAlex allows 10/s, Crossref more).
_THROTTLES = {
    'api.openalex.org': Throttle(0.15),
    'api.crossref.org': Throttle(0.1),
    'api.datacite.org': Throttle(0.1),
    'doi.org': Throttle(0.1),
}


# =============================================================================
# HTTP: throttled, retried, cached
# =============================================================================

class _Transient(Exception):
    """Short 429 / 5xx / network error: worth retrying."""


class Unavailable(Exception):
    """Host is out of budget / blocked for a long time; do not retry, fall back."""


# Retry-After longer than this means "budget exhausted", not "slow down".
_MAX_RETRY_AFTER = 60
_blocked_until = {}


_client = None
_client_lock = threading.Lock()
_cache = {}
_cache_lock = threading.Lock()
_warned_no_contact = False


def _http():
    global _client, _warned_no_contact
    with _client_lock:
        if _client is None:
            contact = settings.CONTACT_EMAIL
            agent = 'Kraper-RAG/1.0'
            if contact:
                agent += f' (mailto:{contact})'
            elif not _warned_no_contact:
                logger.warning("CONTACT_EMAIL not set: OpenAlex/Crossref lookups use the common pool")
                _warned_no_contact = True
            _client = httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0),
                                   headers={'User-Agent': agent}, follow_redirects=False)
        return _client


@retry(stop=stop_after_attempt(4), wait=wait_exponential(multiplier=1, min=1, max=10),
       retry=retry_if_exception_type(_Transient), reraise=True)
def _request(method, url, params=None):
    host = httpx.URL(url).host
    if _blocked_until.get(host, 0) > time.monotonic():
        raise Unavailable(f'{host} unavailable (rate budget exhausted)')
    if host in _THROTTLES:
        _THROTTLES[host].wait()
    headers = {}
    if host == 'api.openalex.org' and settings.OPENALEX_API_KEY:
        headers['Authorization'] = f'Bearer {settings.OPENALEX_API_KEY}'
    try:
        response = _http().request(method, url, params=params, headers=headers)
    except httpx.TransportError as e:
        raise _Transient(f'{host}: {e}') from e
    if response.status_code == 429:
        try:
            wait = int(float(response.headers.get('retry-after', '0')))
        except ValueError:
            wait = 0
        if wait > _MAX_RETRY_AFTER:
            _blocked_until[host] = time.monotonic() + wait
            hint = ' (set OPENALEX_API_KEY)' if host == 'api.openalex.org' and not settings.OPENALEX_API_KEY else ''
            logger.error("%s: rate budget exhausted, unavailable for %ds%s", host, wait, hint)
            raise Unavailable(f'{host}: HTTP 429, retry after {wait}s')
        raise _Transient(f'{host}: HTTP 429')
    if response.status_code >= 500:
        raise _Transient(f'{host}: HTTP {response.status_code}')
    return response


def _cached(key, fetch):
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = fetch()
    with _cache_lock:
        _cache[key] = (now + CACHE_TTL, value)
    return value


def _get_json(url, params=None):
    """Parsed JSON, or None on 404. Raises on other failures (never cached)."""
    def fetch():
        response = _request('GET', url, params)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
    return _cached(('GET', url, json.dumps(params or {}, sort_keys=True)), fetch)


# Shared with core/conference_scraper.py (same throttles, retry, cache, key and breaker).
get_json = _get_json


def doi_resolves(doi):
    """(True, note) if doi.org knows the DOI (it redirects to the landing page)."""
    def fetch():
        try:
            response = _request('HEAD', f'{DOI_ORG}/{doi}')
        except Exception as e:
            return False, f'doi.org lookup failed: {e}'
        if 300 <= response.status_code < 400 and response.headers.get('location'):
            return True, f"doi.org HTTP {response.status_code} -> {response.headers['location']}"
        if response.status_code == 200:
            return True, 'doi.org HTTP 200'
        return False, f'doi.org HTTP {response.status_code}'
    return _cached(('DOI', doi.lower()), fetch)


# =============================================================================
# Normalised work records
# =============================================================================

@dataclass
class Work:
    title: str
    authors: list = field(default_factory=list)   # [(given, family)]
    venue: Optional[str] = None
    volume: Optional[str] = None
    issue: Optional[str] = None
    pages: Optional[str] = None
    year: Optional[int] = None
    doi: Optional[str] = None
    url: Optional[str] = None
    provider: str = ''             # where the metadata came from
    abstract: Optional[str] = None
    cited_by: Optional[int] = None


def _clean_text(s):
    s = html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))   # JATS / HTML tags
    return re.sub(r'\s+', ' ', s).strip()


def _bare_doi(doi):
    if not doi:
        return None
    doi = re.sub(r'^(https?://(dx\.)?doi\.org/|doi:)', '', doi.strip(), flags=re.I)
    return doi.rstrip('.,;') or None


def _split_name(display):
    parts = (display or '').strip().split()
    if not parts:
        return None
    return (' '.join(parts[:-1]), parts[-1])


def _year(value):
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2100 else None


def _abstract_from_index(index):
    if not index:
        return None
    positions = [(p, word) for word, ps in index.items() for p in ps]
    return ' '.join(word for _, word in sorted(positions))


def work_from_openalex(w):
    location = w.get('primary_location') or {}
    biblio = w.get('biblio') or {}
    first, last = biblio.get('first_page'), biblio.get('last_page')
    doi = _bare_doi(w.get('doi'))
    return Work(
        title=_clean_text(w.get('display_name') or w.get('title')),
        authors=[n for n in (_split_name((a.get('author') or {}).get('display_name')) for a in w.get('authorships') or []) if n],
        venue=((location.get('source') or {}).get('display_name')),
        volume=biblio.get('volume'),
        issue=biblio.get('issue'),
        pages=f'{first}–{last}' if first and last and first != last else first,
        year=_year(w.get('publication_year')),
        doi=doi,
        url=f'{DOI_ORG}/{doi}' if doi else location.get('landing_page_url'),
        provider='openalex',
        abstract=_abstract_from_index(w.get('abstract_inverted_index')),
        cited_by=w.get('cited_by_count'),
    )


def work_from_crossref(m):
    issued = [None]
    for key in ('issued', 'published-print', 'published-online'):
        parts = ((m.get(key) or {}).get('date-parts') or [[None]])[0]
        if parts and parts[0]:
            issued = parts
            break
    # A conference paper is cited by the conference year; Crossref's issued date
    # can predate it (BLEU: issued 2001, ACL event July 2002).
    event = (((m.get('event') or {}).get('start') or {}).get('date-parts') or [[None]])[0]
    if m.get('type') == 'proceedings-article' and event and event[0]:
        issued = event
    doi = _bare_doi(m.get('DOI'))
    return Work(
        title=_clean_text((m.get('title') or [''])[0]),
        authors=[(a.get('given') or '', a['family']) for a in m.get('author') or [] if a.get('family')],
        venue=_clean_text((m.get('container-title') or [None])[0]) or None,
        volume=m.get('volume'),
        issue=m.get('issue'),
        pages=(m.get('page') or '').replace('-', '–') or None,
        year=_year(issued[0] if issued else None),
        doi=doi,
        url=f'{DOI_ORG}/{doi}' if doi else m.get('URL'),
        provider='crossref',
        abstract=_clean_text(m.get('abstract')) or None,
        cited_by=m.get('is-referenced-by-count'),
    )


def work_from_datacite(a):
    doi = _bare_doi(a.get('doi'))
    authors = []
    for c in a.get('creators') or []:
        if c.get('familyName'):
            authors.append((c.get('givenName') or '', c['familyName']))
        elif c.get('name'):
            if ', ' in c['name']:                        # "Family, Given"
                family, given = c['name'].split(', ', 1)
                authors.append((given, family))
            else:
                authors.append(_split_name(c['name']))
    return Work(
        title=_clean_text((a.get('titles') or [{}])[0].get('title')),
        authors=[x for x in authors if x],
        venue=a.get('publisher') if isinstance(a.get('publisher'), str) else (a.get('publisher') or {}).get('name'),
        year=_year(a.get('publicationYear')),
        doi=doi,
        url=f'{DOI_ORG}/{doi}' if doi else None,
        provider='datacite',
    )


def fetch_by_doi(doi):
    """Best metadata for a DOI: Crossref, then DataCite (arXiv lives there), then OpenAlex."""
    doi = _bare_doi(doi)
    for url, convert in ((f'{CROSSREF}/works/{doi}', lambda d: work_from_crossref(d['message'])),
                         (f'{DATACITE}/dois/{doi}', lambda d: work_from_datacite(d['data']['attributes'])),
                         (f'{OPENALEX}/works/doi:{doi}', work_from_openalex)):
        try:
            data = _get_json(url)
        except Unavailable:
            continue
        if data:
            return convert(data)
    return None


# =============================================================================
# Title matching
# =============================================================================

def norm_title(s):
    s = _clean_text(s).lower().replace('&', ' and ')
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def titles_match(a, b):
    """Same work? Exact/near-identical, or one is the other minus its subtitle."""
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return False
    if na == nb or difflib.SequenceMatcher(None, na, nb).ratio() >= TITLE_MATCH:
        return True
    short, long_ = sorted((na, nb), key=len)
    return len(short.split()) >= 4 and long_.startswith(short + ' ')


# =============================================================================
# Corpus resolution (run offline; results committed)
# =============================================================================

_PDF_DOI = re.compile(r'\b(10\.\d{4,9}/[^\s"<>]+)', re.I)
_PDF_ARXIV = re.compile(r'arXiv:\s?(\d{4}\.\d{4,5})(v\d+)?', re.I)
_YEAR = re.compile(r'\b(19[5-9]\d|20[0-3]\d)\b')


@dataclass
class PdfEvidence:
    """What the corpus PDF itself says, used to confirm a candidate record."""
    text: str                       # first page, normalised for matching
    doi: Optional[str]
    arxiv: Optional[str]
    years: set


def _ascii_words(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def pdf_evidence(pdf_path):
    from pypdf import PdfReader
    reader = PdfReader(str(pdf_path))
    raw = (reader.pages[0].extract_text() or '') if reader.pages else ''
    meta = ' '.join(str(v) for v in (reader.metadata or {}).values())
    doi = _PDF_DOI.search(raw) or _PDF_DOI.search(meta)
    arxiv = _PDF_ARXIV.search(raw) or _PDF_ARXIV.search(meta)
    return PdfEvidence(
        text=f' {_ascii_words(raw)} ',
        doi=_bare_doi(doi.group(1)) if doi else None,
        arxiv=arxiv.group(1) if arxiv else None,
        years={int(y) for y in _YEAR.findall(raw)},
    )


def _main_title(s):
    return norm_title(re.split(r'[:?]', s or '', maxsplit=1)[0])


def _authors_on_page(work, evidence):
    """At least one author surname appears on the PDF's first page."""
    for _, family in work.authors:
        name = _ascii_words(family)
        if len(name) >= 2 and f' {name} ' in evidence.text:
            return True
    return False


def _corpus_match(work, title, evidence, printed_in_pdf=False):
    """
    (ok, reason). Title must match. For records found by searching, one of
    their authors must also be printed on the PDF's first page. An identifier
    printed in the PDF itself only needs the title check.
    """
    same_title = titles_match(work.title, title)
    # Registries sometimes keep only the part before the colon ("BLEU"); accept
    # that only when the authors confirm it.
    main_only = not same_title and _main_title(work.title) == _main_title(title) and _main_title(title)
    if not (same_title or main_only):
        return False, f'title mismatch ({work.title[:60]!r})'
    if printed_in_pdf and same_title:
        return True, 'identifier printed in pdf + title match'
    if evidence is None:
        return (True, 'title match') if same_title else (False, 'main-title match needs author evidence')
    if not work.authors:
        return False, 'no authors to check against the PDF'
    if not _authors_on_page(work, evidence):
        return False, 'no listed author appears on the PDF first page'
    return True, 'title + author match' if same_title else 'main title + author match'


def _url_resolves(url):
    def fetch():
        try:
            host = httpx.URL(url).host
            if host in _THROTTLES:
                _THROTTLES[host].wait()
            response = _http().get(url, follow_redirects=True)
        except Exception as e:
            return False, f'{url}: {e}'
        return response.status_code < 400, f'{url} HTTP {response.status_code}'
    return _cached(('URL', url), fetch)


def _identifier_check(work):
    """(verified, doi, url, note): a DOI that resolves, else a landing URL that does."""
    notes = []
    if work.doi:
        ok, note = doi_resolves(work.doi)
        if ok:
            return True, work.doi, f'{DOI_ORG}/{work.doi}', note
        notes.append(f'doi {work.doi}: {note}')
    if work.url and not work.url.startswith(DOI_ORG):
        ok, note = _url_resolves(work.url)
        if ok:
            return True, None, work.url, '; '.join(notes + [note])
        notes.append(note)
    return False, None, None, '; '.join(notes) or 'no DOI or URL'


def _openalex_title_candidates(title):
    query = re.sub(r'[,:"?|]', ' ', title)   # commas/colons break OpenAlex filter syntax
    results = []
    for q in dict.fromkeys((query, re.split(r'[:?]', title)[0])):   # full title, then main title
        data = _get_json(f'{OPENALEX}/works', {
            'filter': f'title.search:{q}', 'per_page': 25,
            'select': 'id,doi,display_name,publication_year,cited_by_count,type,authorships,primary_location,biblio',
        }) or {}
        results += data.get('results', [])
    seen, out = set(), []
    for w in results:
        if w['id'] not in seen:
            seen.add(w['id'])
            out.append(w)
    return out


def _datacite_arxiv_candidates(title):
    query = re.sub(r'["\\]', ' ', title)
    try:
        data = _get_json(f'{DATACITE}/dois', {'query': f'titles.title:"{query}"',
                                              'client-id': 'arxiv.content', 'page[size]': 5}) or {}
    except Unavailable:
        return []
    return [work_from_datacite(item['attributes']) for item in data.get('data', [])]


def _crossref_title_candidates(title):
    data = _get_json(f'{CROSSREF}/works', {'query.bibliographic': title, 'rows': 10}) or {}
    return (data.get('message') or {}).get('items', [])


def _rank(work, evidence):
    """
    Prefer records with a venue (a technical-report mirror of the same paper
    has none), then the year the PDF prints, then published over preprint,
    then the earliest (originals before reprints).
    """
    printed = evidence is not None and work.year in evidence.years
    preprint = 'arxiv' in (work.doi or '').lower() or 'arxiv' in (work.venue or '').lower()
    return (not work.venue, not printed, preprint, work.year or 9999)


def resolve_corpus_paper(title, pdf_path=None):
    """
    Bibliographic record for one corpus PDF, keyed by its verified title.
    A candidate is accepted only if its title matches, (with a PDF) one of its
    authors is printed on the PDF's first page, and its DOI or URL resolves.
    """
    evidence = pdf_evidence(pdf_path) if pdf_path else None
    tried = []

    def attempt(work, method, printed_in_pdf=False):
        ok, why = _corpus_match(work, title, evidence, printed_in_pdf)
        if not ok:
            tried.append(f'{method}: {why}')
            return None
        verified, doi, url, note = _identifier_check(work)
        if not verified:
            tried.append(f'{method}: {note}')
            return None
        return work, method, doi, url, note

    accepted = None

    # 1. Identifiers the PDF prints about itself.
    if evidence:
        for candidate, how in ((evidence.doi, 'doi printed in pdf'),
                               (f'10.48550/arXiv.{evidence.arxiv}' if evidence.arxiv else None, 'arxiv id printed in pdf')):
            if candidate and not accepted:
                work = fetch_by_doi(candidate)
                if work:
                    accepted = attempt(work, how, printed_in_pdf=True)
                else:
                    tried.append(f'{how} {candidate}: unknown DOI')

    # 2. Same-title records on OpenAlex (enriched from the DOI's own registry), 3. Crossref.
    if not accepted:
        works = []
        try:
            candidates = _openalex_title_candidates(title)
        except Unavailable as e:
            candidates = []
            tried.append(f'openalex skipped: {e}')
        for w in candidates:
            work = work_from_openalex(w)
            if work.doi:
                richer = fetch_by_doi(work.doi)
                if richer:
                    if work.url and not work.url.startswith(DOI_ORG):
                        richer.url = work.url   # keep the landing page as a fallback identifier
                    work = richer if richer.authors else work
            works.append((work, f"openalex {w['id'].rsplit('/', 1)[-1]}"))
        for work, how in sorted(works, key=lambda x: _rank(x[0], evidence)):
            accepted = attempt(work, how)
            if accepted:
                break
        if not works and candidates:
            tried.append('openalex: no usable results')

    if not accepted:
        works = [work_from_crossref(m) for m in _crossref_title_candidates(title)]
        for work in sorted(works, key=lambda w: _rank(w, evidence)):
            accepted = attempt(work, 'crossref title search')
            if accepted:
                break

    # 4. arXiv (via DataCite, no key needed) for preprints with no id printed in the PDF.
    if not accepted:
        for work in _datacite_arxiv_candidates(title):
            accepted = attempt(work, 'datacite arxiv title search')
            if accepted:
                break

    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    if not accepted:
        # Keep only the informative part of the trail.
        relevant = [t for t in tried if 'title mismatch' not in t] or tried[:3]
        return {'title': title, 'verified': False, 'method': None,
                'note': 'unresolved: ' + '; '.join(relevant[:6]), 'checked_at': now}

    work, method, doi, url, note = accepted
    record = asdict(work)
    record.pop('abstract', None)
    record.update(title=title, resolved_title=work.title, doi=doi, url=url, verified=True,
                  method=method, note=note, checked_at=now, verified_at=now)
    return record


def build_corpus_references(force=False):
    """Resolve every PDF in titles.json into corpus_references.json."""
    titles = json.loads((settings.PDF_DIRECTORY / 'titles.json').read_text(encoding='utf-8'))
    existing = {}
    if CORPUS_REFERENCES_FILE.exists() and not force:
        existing = json.loads(CORPUS_REFERENCES_FILE.read_text(encoding='utf-8'))
    out = {}
    for name in sorted(titles, key=lambda n: int(n.split('_')[0]) if n.split('_')[0].isdigit() else 0):
        if name in existing and existing[name].get('verified'):
            out[name] = existing[name]
            continue
        try:
            record = resolve_corpus_paper(titles[name], settings.PDF_DIRECTORY / name)
        except Exception as e:
            record = {'title': titles[name], 'verified': False, 'method': None,
                      'note': f'lookup failed: {e}', 'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        out[name] = record
        logger.info("%-4s %s  %s", 'OK' if record['verified'] else '--', name[:50], record.get('method') or record['note'])
    CORPUS_REFERENCES_FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    logger.info("%d/%d corpus papers verified -> %s", sum(r['verified'] for r in out.values()), len(out), CORPUS_REFERENCES_FILE)
    return out


_corpus_refs = None


def corpus_references():
    global _corpus_refs
    if _corpus_refs is None:
        if CORPUS_REFERENCES_FILE.exists():
            _corpus_refs = json.loads(CORPUS_REFERENCES_FILE.read_text(encoding='utf-8'))
        else:
            logger.warning("%s missing: corpus citations will be unverified", CORPUS_REFERENCES_FILE.name)
            _corpus_refs = {}
    return _corpus_refs


# =============================================================================
# Literature search (per paper, before generation)
# =============================================================================

def _topic_query(questionnaire):
    topic = re.sub(r'\[[^\]]*\]', ' ', questionnaire.get('research_topic') or '')   # drop "[tags]"
    topic = re.sub(r'\s+', ' ', topic).strip()
    return topic or (questionnaire.get('domain') or '').strip()


def search_literature(questionnaire, limit=LITERATURE_LIMIT, relevance=None):
    """
    Up to `limit` real works on the paper's topic, each with an abstract and a
    DOI that resolves. Fewer (or none) is a valid answer.

    relevance(query, texts) -> cosine similarities. When given, works below
    MIN_LITERATURE_SIMILARITY are dropped and the rest ranked by similarity
    with a small citation-count bonus (search engines rank by text match only,
    which lets "attention-deficit disorder" into an attention-mechanism paper).
    """
    query = _topic_query(questionnaire)
    if not query:
        return []

    works, seen = [], set()
    for q in _literature_queries(questionnaire, query):
        try:
            data = _get_json(f'{OPENALEX}/works', {
                'search': q,
                'filter': 'has_doi:true,has_abstract:true,type:article|conference-paper|preprint|review|book-chapter',
                'per_page': LITERATURE_PER_QUERY,
                'select': 'id,doi,display_name,publication_year,authorships,primary_location,biblio,'
                          'abstract_inverted_index,cited_by_count',
            }) or {}
        except Exception as e:   # includes Unavailable (budget exhausted / no key)
            logger.warning("OpenAlex literature search failed for %r: %s", q, e)
            continue
        for w in (work_from_openalex(r) for r in data.get('results', [])):
            key = (w.doi or '').lower() or norm_title(w.title or '')
            if key and key not in seen:
                seen.add(key)
                works.append(w)
    if not works:
        logger.warning("OpenAlex gave no literature for %r; trying Crossref", query)

    if not works:
        try:
            # Peer-reviewed types only: an unfiltered search is dominated by preprint
            # servers and version duplicates.
            data = _get_json(f'{CROSSREF}/works', {
                'query.bibliographic': query, 'rows': 40,
                'filter': 'has-abstract:true,type:journal-article,type:proceedings-article,type:book-chapter',
            }) or {}
            works = [work_from_crossref(m) for m in (data.get('message') or {}).get('items', [])]
        except Exception as e:
            logger.warning("Crossref literature search failed for %r: %s", query, e)

    works = [w for w in works if w.doi and w.title and w.abstract]
    if relevance and works:
        similarities = relevance(query, [f'{w.title}. {w.abstract[:RELEVANCE_CHARS]}' for w in works])
        scored = [(sim + 0.05 * math.log10(1 + (w.cited_by or 0)), w)
                  for sim, w in zip(similarities, works) if sim >= MIN_LITERATURE_SIMILARITY]
        logger.info("Literature for %r: %d of %d candidates relevant", query, len(scored), len(works))
        works = [w for _, w in sorted(scored, key=lambda x: -x[0])]

    unique, seen_titles = [], set()
    for work in works:
        if norm_title(work.title) not in seen_titles:      # same work under another DOI (version, reprint)
            seen_titles.add(norm_title(work.title))
            unique.append(work)
    # DOI checks in parallel, a few more than needed so a dead DOI does not cost a slot.
    candidates = unique[:limit + 6]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = list(pool.map(lambda w: doi_resolves(w.doi), candidates))
    offered = []
    for work, (ok, note) in zip(candidates, checks):
        if len(offered) >= limit:
            break
        if not ok:
            logger.info("Skipping %s: %s", work.doi, note)
            continue
        work.url = f'{DOI_ORG}/{work.doi}'
        offered.append(work)
    logger.info("Literature for %r: %d work(s) offered", query, len(offered))
    return offered


def _key_terms(text, n):
    words = [w for w in re.findall(r'[A-Za-z][A-Za-z0-9-]+', text or '') if w.lower() not in _QUERY_STOP]
    out = []
    for w in words:
        if w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out[:n]


def _literature_queries(questionnaire, topic):
    """The topic, then the related approaches (or algorithms) as a second, method-side search."""
    queries = [topic]
    for field_name in ('related_approaches', 'algorithms', 'approach_overview'):
        terms = _key_terms(questionnaire.get(field_name), 6)
        if len(terms) >= 2:
            second = ' '.join(terms)
            if second.lower() != topic.lower():
                queries.append(second)
            break
    return queries


# =============================================================================
# Registry: the numbered sources the model may cite
# =============================================================================

@dataclass
class Source:
    number: int
    kind: str                       # 'corpus' | 'literature'
    title: str
    filename: Optional[str] = None  # corpus
    work: Optional[Work] = None     # literature


class Registry:
    """
    Numbers every citable source once per paper: corpus PDFs in the order
    sections first retrieve them, then literature. `shown[section_key]` is the
    set of numbers that section was given, which is all it may cite.
    """

    def __init__(self, retrieved, literature):
        self.sources = {}
        self._by_file = {}
        self.shown = {}

        for section in SECTIONS:
            for chunk in retrieved.get(section.key, []):
                if chunk['source'] not in self._by_file:
                    number = len(self.sources) + 1
                    self._by_file[chunk['source']] = number
                    self.sources[number] = Source(number, 'corpus', chunk['title'] or chunk['source'],
                                                  filename=chunk['source'])

        corpus_titles = {norm_title(s.title) for s in self.sources.values()}
        self.literature = []
        for work in literature:
            if norm_title(work.title) in corpus_titles:
                continue   # already citable through the corpus
            number = len(self.sources) + 1
            self.sources[number] = Source(number, 'literature', work.title, work=work)
            self.literature.append(number)

        for section in SECTIONS:
            if not section.llm or not section.cites:
                self.shown[section.key] = set()
                continue
            numbers = {self._by_file[c['source']] for c in retrieved.get(section.key, [])}
            self.shown[section.key] = numbers | set(self.literature)

    def number_for_file(self, filename):
        return self._by_file[filename]

    def literature_block(self):
        if not self.literature:
            return ''
        lines = []
        for number in self.literature:
            w = self.sources[number].work
            abstract = (w.abstract or '')[:ABSTRACT_CHARS].rstrip()
            lines.append(f'[{number}] "{w.title}" ({w.year or "n.d."}). Abstract: {abstract}...')
        return '\n'.join(lines)

    def summary(self):
        return {
            'offered': len(self.sources),
            'corpus': len(self._by_file),
            'literature': len(self.literature),
        }


# =============================================================================
# Reconciliation of in-text markers
# =============================================================================

# [3]  [1, 4]  [2-5]  [2–5], with the whitespace before it (dropped if stripped)
_MARKER = re.compile(r'(\s*)\[(\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*)\]')
_MAX_RANGE = 20


def _marker_numbers(inner):
    """Numbers in a marker, or None when it is not a citation (e.g. an interval [0, 1])."""
    numbers = []
    for part in re.split(r'\s*,\s*', inner):
        bounds = re.split(r'\s*[–—-]\s*', part)
        if len(bounds) == 2:
            lo, hi = int(bounds[0]), int(bounds[1])
            if lo >= hi or hi - lo > _MAX_RANGE:
                return None
            numbers.extend(range(lo, hi + 1))
        else:
            numbers.append(int(bounds[0]))
    if 0 in numbers:
        return None
    return numbers


def _numbers_in(text):
    found = set()
    for m in _MARKER.finditer(text or ''):
        found.update(_marker_numbers(m.group(2)) or [])
    return found


def reconcile(texts, registry, prior_chars):
    """
    Rewrite [n] markers so they match the final reference list.

    A number survives only if it exists in the registry AND was shown to that
    section (stage-2 sections also saw the markers inside the earlier text
    they were given). Survivors are renumbered 1..k in order of first
    appearance. Returns (new_texts, cited_sources_in_order, stats).
    """
    final = {}
    stats = {'markers_found': 0, 'kept': 0, 'stripped_unknown': 0, 'stripped_not_shown': 0}
    new_texts = {}

    for section in SECTIONS:
        if section.key not in texts:
            continue
        allowed = set(registry.shown.get(section.key, set()))
        for prior_key in section.prior:
            allowed |= _numbers_in((texts.get(prior_key) or '')[:prior_chars]) & registry.shown.get(prior_key, set())

        def replace(match, allowed=allowed):
            numbers = _marker_numbers(match.group(2))
            if numbers is None:
                return match.group(0)
            keep = []
            for n in numbers:
                stats['markers_found'] += 1
                if n not in registry.sources:
                    stats['stripped_unknown'] += 1
                elif n not in allowed:
                    stats['stripped_not_shown'] += 1
                else:
                    stats['kept'] += 1
                    keep.append(n)
            if not keep:
                return ''
            finals = [final.setdefault(n, len(final) + 1) for n in dict.fromkeys(keep)]
            return match.group(1) + ', '.join(f'[{f}]' for f in finals)

        new_texts[section.key] = _MARKER.sub(replace, texts[section.key])

    stats['stripped_total'] = stats['stripped_unknown'] + stats['stripped_not_shown']
    stats['renumbered'] = sum(1 for old, new in final.items() if old != new)
    cited = [registry.sources[n] for n in sorted(final, key=final.get)]
    return new_texts, cited, stats


# =============================================================================
# IEEE formatting and reference rows
# =============================================================================

def _initials(given):
    out = []
    for token in given.replace('.', ' ').split():
        pieces = [p for p in token.split('-') if p]
        if pieces:
            out.append('-'.join(f'{p[0].upper()}.' for p in pieces))
    return ' '.join(out)


def ieee_name(given, family):
    initials = _initials(given or '')
    return f'{initials} {family}'.strip()


def ieee_authors(authors):
    names = [ieee_name(g, f) for g, f in authors if f]
    if not names:
        return ''
    if len(names) > MAX_AUTHORS:
        return f'{names[0]} et al.'
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f'{names[0]} and {names[1]}'
    return ', '.join(names[:-1]) + f', and {names[-1]}'


def ieee_citation(number, title, authors=(), venue=None, volume=None, issue=None, pages=None, year=None, doi=None):
    """[n] A. Author, B. Author, "Title," Venue, vol. X, no. Y, pp. Z, Year."""
    arxiv = re.match(r'10\.48550/arxiv\.(.+)$', doi or '', re.I)
    if arxiv:
        venue, volume, issue, pages = f'arXiv preprint arXiv:{arxiv.group(1)}', None, None, None

    tail = [p for p in (
        venue,
        f'vol. {volume}' if volume else None,
        f'no. {issue}' if issue else None,
        # Only a full range: a lone start page would read as a one-page paper.
        f'pp. {pages}' if pages and '–' in str(pages) else None,
        str(year) if year else None,
    ) if p]

    # IEEE nests quotes as single quotes inside the double-quoted title.
    title = title.strip().replace('"', "'")
    ends_in_punct = title[-1:] in '?!'
    author_part = ieee_authors(authors)
    head = f'{author_part}, ' if author_part else ''
    if tail:
        quoted = f'"{title}"' if ends_in_punct else f'"{title},"'
        return f'[{number}] {head}{quoted} ' + ', '.join(tail) + '.'
    return f'[{number}] {head}"{title}{"" if ends_in_punct else "."}"'


def _row(position, title, work_fields, source, verified, note, verified_at=None):
    authors = [tuple(a) for a in work_fields.get('authors') or []]
    doi = work_fields.get('doi')
    url = work_fields.get('url') or (f'{DOI_ORG}/{doi}' if doi else None)
    return {
        'position': position,
        'raw_citation': ieee_citation(position, title, authors, work_fields.get('venue'), work_fields.get('volume'),
                                      work_fields.get('issue'), work_fields.get('pages'), work_fields.get('year'), doi),
        'title': title,
        'authors': '; '.join(f'{g} {f}'.strip() for g, f in authors) or None,
        'venue': work_fields.get('venue'),
        'year': _year(work_fields.get('year')),
        'doi': doi,
        'url': url,
        'source': source,
        # Only a DOI that actually resolved counts. The table's check constraint
        # (verified needs a DOI or URL) is left to enforce the rest.
        'is_verified': bool(verified),
        'verified_at': verified_at if verified else None,
        'verification_note': note,
    }


def build_reference_rows(cited):
    """paper_references rows, position = final citation number."""
    corpus = corpus_references()
    rows = []
    for position, source in enumerate(cited, start=1):
        if source.kind == 'corpus':
            record = corpus.get(source.filename)
            if record and record.get('verified'):
                rows.append(_row(position, record['title'], record, 'faiss_corpus', True,
                                 f"retrieved from corpus PDF; {record.get('method')}; {record.get('note')}",
                                 record.get('verified_at')))
            else:
                rows.append(_row(position, source.title, {}, 'faiss_corpus', False,
                                 'retrieved from corpus PDF; no DOI or URL could be resolved'
                                 + (f" ({record['note']})" if record else '')))
        else:
            work = source.work
            ok, note = doi_resolves(work.doi)
            fields = asdict(work)
            # Search results often lack venue/pages; the DOI's own record has them.
            try:
                richer = fetch_by_doi(work.doi)
                if richer and titles_match(richer.title, work.title):
                    for key in ('venue', 'volume', 'issue', 'pages', 'year'):
                        fields[key] = getattr(richer, key) or fields[key]
                    if richer.authors:
                        fields['authors'] = richer.authors
            except Exception as e:
                logger.info("Could not enrich %s: %s", work.doi, e)
            rows.append(_row(position, work.title, fields, work.provider, ok,
                             f'found by {work.provider} topic search; {note}',
                             datetime.now(timezone.utc).isoformat(timespec='seconds')))
    return rows


def references_text(rows):
    return '\n'.join(r['raw_citation'] for r in rows)


if __name__ == '__main__':
    from config.log import configure_logging
    configure_logging()
    if len(sys.argv) > 1 and sys.argv[1] == 'build-corpus':
        build_corpus_references(force='--force' in sys.argv)
    else:
        print('usage: python core/citations.py build-corpus [--force]')
