"""
Conference finder: real sources only.

Every date, deadline, location and acronym comes from a source that published
it. Nothing is generated or estimated: an unknown field is stored as NULL and
the UI says "unknown". If every source fails the result is empty, with a
per-source status explaining why.

Sources, in order:
  a. OpenAlex /sources (type:conference) - real venue metadata (name, acronym,
     homepage, h-index). No dates. Needs OPENALEX_API_KEY in practice: the
     no-key budget is shared per IP (see core/citations.py).
  b. WikiCFP - calls for papers with dates, location and submission deadline,
     plus the organisers' link from each event page. The topic's category page
     (CFPs the organisers tagged with it) is used first; full-text search, which
     matches any CFP that mentions the words, only when the category is empty.
     Markup changes or a failed fetch count as zero results.
  c. DBLP venue search - venue names and acronyms. dblp.org currently puts its
     API behind an anti-bot (Anubis) proof-of-work page; that is detected and
     reported as "blocked", never worked around.

Rows are merged on a normalised acronym (year and punctuation stripped), so the
same venue from two sources becomes one row: a WikiCFP edition picks up the
OpenAlex/DBLP series metadata. Past submission deadlines, finished conferences,
journals, and (with an embedder) venues whose name is unrelated to the topic
are dropped.

The only LLM use is describe(): a one-sentence scope description and a
domain-fit note. It cannot set any other field, and text mentioning a date,
number, ranking or index is discarded.
"""

import copy
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from core.citations import Unavailable, get_json
from core.llm_client import get_llm_client
from core.throttle import Throttle

logger = logging.getLogger(__name__)

WIKICFP = 'http://www.wikicfp.com'
WIKICFP_SEARCH = f'{WIKICFP}/cfp/servlet/tool.search'
WIKICFP_CATEGORY = f'{WIKICFP}/cfp/call'
DBLP_VENUES = 'https://dblp.org/search/venue/api'
OPENALEX_SOURCES = 'https://api.openalex.org/sources'

WIKICFP_PAGES = 3            # 20 events per page
# Organisers' links come from one extra page per event. WikiCFP resets
# connections when crawled hard, so this is capped, short-timeout, time-boxed,
# and abandoned after consecutive failures (the link is then just unknown).
WIKICFP_DETAIL_LIMIT = 10
WIKICFP_DETAIL_TIMEOUT = 4.0
WIKICFP_DETAIL_BUDGET = 6.0      # seconds for all event pages together (fetched 3 at a time)
WIKICFP_DETAIL_WORKERS = 3
# Rows past the budget get their link on click instead: /go/wikicfp/<id>
# resolves the organisers' link then (resolve_link) and redirects to it.
WIKICFP_CACHE_TTL = 600          # a topic's WikiCFP rows, shared with the journal finder
BLOCKED_RETRY = 6 * 3600         # skip a source this long after it answered with an anti-bot page
VENUE_LIMIT = 15             # OpenAlex / DBLP venues kept per query
DESCRIBE_LIMIT = 20
# Cosine similarity (MiniLM) of venue name to topic. Measured for "computer
# vision" on WikiCFP: vision / image processing / pattern recognition venues
# 0.35-0.62; robotics, general CS, networking, sports tech 0.06-0.34.
MIN_VENUE_SIMILARITY = 0.35
_JOURNAL = re.compile(r'\bjournal\b', re.I)

_USER_AGENT = 'Kraper-RAG/1.0 (academic conference finder)'
_throttles = {'www.wikicfp.com': Throttle(0.5), 'dblp.org': Throttle(1.0)}   # polite crawling
_wikicfp_cache = {}               # query -> (fetched_at, venues, status)
_link_cache = {}                  # WikiCFP event id -> organisers' link (or None)
_blocked_until = {}               # source -> time.time() before which it is not asked again
_cache_lock = threading.Lock()


# =============================================================================
# Row model
# =============================================================================

@dataclass
class Venue:
    key: str                              # normalised acronym, the merge key
    external_id: str
    name: str
    acronym: Optional[str] = None
    location: Optional[str] = None
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    dates_text: Optional[str] = None
    submission_deadline: Optional[date] = None
    deadline_text: Optional[str] = None
    website: Optional[str] = None
    h_index: Optional[int] = None
    description: Optional[str] = None
    sources: dict = field(default_factory=dict)   # source -> {"url": ..., "id": ...}
    notes: dict = field(default_factory=dict)     # e.g. domain_fit (LLM, subjective)

    def expired(self, today):
        if self.submission_deadline and self.submission_deadline < today:
            return True
        if self.ends_on and self.ends_on < today:
            return True
        return bool(not self.submission_deadline and not self.ends_on and self.starts_on and self.starts_on < today)


@dataclass
class SourceStatus:
    status: str                     # ok | empty | failed | blocked | unavailable
    count: int = 0
    detail: Optional[str] = None


def normalize_acronym(text):
    """'CVPR 2027' / 'IEEE-CVPR'26' / 'cvpr' -> 'cvpr'."""
    text = re.sub(r"(?:19|20)\d{2}|'\d{2}\b", ' ', text or '')
    text = re.sub(r'\b\d+(st|nd|rd|th)\b', ' ', text, flags=re.I)
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def normalize_query(domain):
    return ' '.join((domain or '').lower().split())


# =============================================================================
# HTTP
# =============================================================================

_client = None


def _http():
    global _client
    if _client is None:
        _client = httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=True,
                               headers={'User-Agent': _USER_AGENT})
    return _client


def _get(url, params=None, timeout=None):
    host = httpx.URL(url).host
    if host in _throttles:
        _throttles[host].wait()
    return _http().get(url, params=params, **({'timeout': timeout} if timeout else {}))


# =============================================================================
# a. OpenAlex
# =============================================================================

def search_openalex(query):
    try:
        data = get_json(OPENALEX_SOURCES, {
            'search': query, 'filter': 'type:conference', 'per_page': VENUE_LIMIT,
            'select': 'id,display_name,abbreviated_title,alternate_titles,homepage_url,summary_stats',
        })
    except Unavailable as e:
        return [], SourceStatus('unavailable', detail=f'{e} (set OPENALEX_API_KEY)')
    except Exception as e:
        return [], SourceStatus('failed', detail=str(e))

    venues = []
    for s in (data or {}).get('results', []):
        acronym = s.get('abbreviated_title') or next(
            (t for t in s.get('alternate_titles') or [] if re.fullmatch(r'[A-Z][A-Za-z0-9&-]{1,15}', t)), None)
        short_id = s['id'].rsplit('/', 1)[-1]
        venues.append(Venue(
            key=normalize_acronym(acronym) or normalize_acronym(s['display_name']),
            external_id=f'openalex:{short_id}',
            name=s['display_name'],
            acronym=acronym,
            website=s.get('homepage_url'),
            h_index=(s.get('summary_stats') or {}).get('h_index'),
            sources={'openalex': {'id': short_id, 'url': s['id']}},
        ))
    return venues, SourceStatus('ok' if venues else 'empty', len(venues))


# =============================================================================
# b. WikiCFP
# =============================================================================

_DATE = re.compile(r'([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})')


def _parse_date(text):
    m = _DATE.search(text or '')
    if not m:
        return None
    try:
        return datetime.strptime(f'{m.group(1)} {m.group(2)} {m.group(3)}', '%b %d %Y').date()
    except ValueError:
        return None


def _clean(text):
    text = re.sub(r'\s+', ' ', text or '').strip()
    return None if not text or text.upper() in ('N/A', 'TBD', 'TBA') else text


def parse_wikicfp_search(html):
    """
    Events from a WikiCFP search page. Each event is a <tr> whose first cell
    (rowspan=2) links to event.showcfp?eventid=N, followed by a <tr> with
    When / Where / Deadline. Anything that does not fit that shape is skipped.
    """
    soup = BeautifulSoup(html, 'html.parser')
    events = {}
    for row in soup.find_all('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) < 2 or cells[0].get('rowspan') != '2':
            continue
        link = cells[0].find('a', href=re.compile(r'event\.showcfp\?eventid=\d+'))
        detail = row.find_next_sibling('tr')
        detail_cells = detail.find_all('td', recursive=False) if detail else []
        if not link or len(detail_cells) < 3:
            continue
        event_id = re.search(r'eventid=(\d+)', link['href']).group(1)
        name = _clean(cells[1].get_text(' '))
        acronym = _clean(link.get_text(' '))
        if not name or not acronym or event_id in events:
            continue

        when = _clean(detail_cells[0].get_text(' '))
        deadline_text = _clean(detail_cells[2].get_text(' '))
        starts, ends = None, None
        if when:
            parts = re.split(r'\s+-\s+', when)
            starts = _parse_date(parts[0])
            ends = _parse_date(parts[-1]) if len(parts) > 1 else starts
        events[event_id] = Venue(
            key=normalize_acronym(acronym),
            external_id=f'wikicfp:{event_id}',
            name=name,
            acronym=acronym,
            location=_clean(detail_cells[1].get_text(' ')),
            starts_on=starts,
            ends_on=ends,
            dates_text=when,
            # The first date is the paper deadline; "(...)" is the abstract deadline.
            submission_deadline=_parse_date(deadline_text),
            deadline_text=deadline_text,
            sources={'wikicfp': {'id': event_id,
                                 'url': f'{WIKICFP}/cfp/servlet/event.showcfp?eventid={event_id}'}},
        )
    return list(events.values())


def organiser_link(event_url):
    """The 'Link:' the organisers posted on the WikiCFP event page, if any. Raises on fetch failure."""
    soup = BeautifulSoup(_get(event_url, timeout=WIKICFP_DETAIL_TIMEOUT).text, 'html.parser')
    label = soup.find(string=re.compile(r'^\s*Link:\s*$'))
    anchor = label.find_next('a', href=True) if label else None
    href = anchor['href'] if anchor else None
    return href if href and href.startswith(('http://', 'https://')) and 'wikicfp.com' not in href else None


def _wikicfp_pages(url, params_for_page, errors):
    events = {}
    for page in range(WIKICFP_PAGES):
        try:
            response = _get(url, params_for_page(page))
            response.raise_for_status()
            found = parse_wikicfp_search(response.text)
        except Exception as e:
            errors.append(f'{url} page {page + 1}: {e}')
            break
        new = [v for v in found if v.external_id not in events]
        events.update((v.external_id, v) for v in new)
        if len(found) < 20 or not new:
            break
    return list(events.values())


def search_wikicfp(query):
    """Category page first; full-text search only if the category has nothing. Cached briefly."""
    with _cache_lock:
        hit = _wikicfp_cache.get(query)
    if hit and time.time() - hit[0] < WIKICFP_CACHE_TTL:
        return copy.deepcopy(hit[1]), copy.deepcopy(hit[2])
    venues, status = _search_wikicfp(query)
    if venues:
        with _cache_lock:
            _wikicfp_cache[query] = (time.time(), copy.deepcopy(venues), copy.deepcopy(status))
    return venues, status


def _search_wikicfp(query):
    errors = []
    venues = _wikicfp_pages(WIKICFP_CATEGORY, lambda p: {'conference': query, 'page': p + 1}, errors)
    how = 'category'
    if not venues:
        venues = _wikicfp_pages(WIKICFP_SEARCH, lambda p: {'q': query, 'year': 'f', 'skip': p * 20}, errors)
        how = 'full-text search'
    for venue in venues:
        venue.sources['wikicfp']['via'] = how
    if not venues:
        return [], SourceStatus('failed' if errors else 'empty', detail='; '.join(errors) or None)
    return venues, SourceStatus('ok', len(venues), f'via {how}' + (f"; {'; '.join(errors)}" if errors else ''))


def resolve_link(event_id):
    """The organisers' link of a WikiCFP event (cached), or None. Raises on fetch failure."""
    event_id = str(event_id)
    with _cache_lock:
        if event_id in _link_cache:
            return _link_cache[event_id]
    link = organiser_link(f'{WIKICFP}/cfp/servlet/event.showcfp?eventid={event_id}')
    with _cache_lock:
        _link_cache[event_id] = link
    return link


def add_organiser_links(venues):
    """
    Organisers' link from the WikiCFP event page for the soonest-deadline rows,
    a few at a time within WIKICFP_DETAIL_BUDGET seconds. The rest are resolved
    when someone opens them (/go/wikicfp/<id>).
    """
    todo = [v for v in venues if 'wikicfp' in v.sources and not v.website][:WIKICFP_DETAIL_LIMIT]
    if not todo:
        return

    def fetch(venue):
        try:
            venue.website = resolve_link(venue.sources['wikicfp']['id'])
        except Exception as e:
            logger.info("WikiCFP event page %s: %s", venue.sources['wikicfp']['url'], e)

    pool = ThreadPoolExecutor(max_workers=WIKICFP_DETAIL_WORKERS, thread_name_prefix='wikicfp')
    done, pending = wait([pool.submit(fetch, v) for v in todo], timeout=WIKICFP_DETAIL_BUDGET)
    pool.shutdown(wait=False, cancel_futures=True)
    if pending:
        logger.info("WikiCFP event pages: %d fetched, %d left to resolve on click", len(done), len(pending))


# =============================================================================
# c. DBLP
# =============================================================================

def search_dblp(query):
    if time.time() < _blocked_until.get('dblp', 0):
        return [], SourceStatus('blocked', detail='dblp.org answered with an anti-bot challenge page recently; '
                                                  'not asked again for a few hours')
    try:
        response = _get(DBLP_VENUES, {'q': query, 'format': 'json', 'h': 30}, timeout=8.0)
    except Exception as e:
        return [], SourceStatus('failed', detail=str(e))
    if 'json' not in response.headers.get('content-type', ''):
        blocked = "not a bot" in response.text[:2000].lower()
        if blocked:
            _blocked_until['dblp'] = time.time() + BLOCKED_RETRY
        return [], SourceStatus('blocked' if blocked else 'failed',
                                detail='dblp.org answered with an anti-bot challenge page' if blocked
                                else f'HTTP {response.status_code}, non-JSON response')
    try:
        hits = response.json()['result']['hits'].get('hit', [])
    except (ValueError, KeyError) as e:
        return [], SourceStatus('failed', detail=f'unexpected JSON: {e}')

    venues = []
    for hit in hits:
        info = hit.get('info') or {}
        if 'conference' not in (info.get('type') or '').lower() or not info.get('venue'):
            continue
        acronym = info.get('acronym')
        venues.append(Venue(
            key=normalize_acronym(acronym) or normalize_acronym(info['venue']),
            external_id=f"dblp:{normalize_acronym(acronym) or hit.get('@id')}",
            name=info['venue'],
            acronym=acronym,
            sources={'dblp': {'id': hit.get('@id'), 'url': info.get('url')}},
        ))
        if len(venues) >= VENUE_LIMIT:
            break
    return venues, SourceStatus('ok' if venues else 'empty', len(venues))


# =============================================================================
# Merge, filter, describe
# =============================================================================

def _absorb(target, series):
    """Copy series-level facts onto an edition; never overwrite what the edition has."""
    target.h_index = target.h_index or series.h_index
    target.website = target.website or series.website
    target.description = target.description or series.description
    for name, ref in series.sources.items():
        target.sources.setdefault(name, ref)


def merge(editions, series_lists):
    series = {}
    for venue in (v for lst in series_lists for v in lst):
        if venue.key in series:
            _absorb(series[venue.key], venue)
        else:
            series[venue.key] = venue

    unique = {}
    for edition in editions:      # the same CFP posted twice under two event ids
        unique.setdefault((edition.key, edition.submission_deadline, edition.starts_on), edition)
    editions = list(unique.values())

    rows, used = [], set()
    for edition in editions:
        match = series.get(edition.key)
        if match:
            _absorb(edition, match)
            used.add(edition.key)
        rows.append(edition)
    rows.extend(v for k, v in series.items() if k not in used)
    return rows


# Years, ordinals, percentages, month names and ranking/indexing claims: facts
# the model would be inventing. ("3D vision" is fine; "since 1983" is not.)
_FACTUAL = re.compile(r'\b\d{4}\b|\b\d+(st|nd|rd|th)\b|\d%|'
                      r'\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|impact|rank|core a|'
                      r'index|scopus|h-index|deadline|held in|located', re.I)


def describe(venues, domain):
    """
    One-sentence scope description + domain-fit note per venue, via the LLM.
    Only these two subjective fields are ever read from its output, and any
    text that states a date, number, ranking or place is thrown away.
    """
    todo = [v for v in venues if not v.description][:DESCRIBE_LIMIT]
    if not todo:
        return
    listing = '\n'.join(f'{i}. {v.name}' + (f' ({v.acronym})' if v.acronym else '') for i, v in enumerate(todo))
    prompt = (
        f'For each academic venue below, write a neutral one-sentence description of its research scope, '
        f'and a short note on how well it fits the field "{domain}".\n'
        'Use only what the venue name itself implies. Do NOT mention dates, years, deadlines, locations, '
        'numbers, rankings, impact factors or indexing.\n'
        'Return only JSON: {"0": {"description": "...", "domain_fit": "..."}, ...}\n\n' + listing
    )
    try:
        text = get_llm_client().complete('You write neutral, non-specific one-line venue summaries. JSON only.',
                                         prompt, max_tokens=1200, temperature=0.2).text
        data = json.loads(text[text.find('{'):text.rfind('}') + 1])
    except Exception as e:
        logger.warning("Venue descriptions skipped: %s", e)
        return
    for i, venue in enumerate(todo):
        item = data.get(str(i)) or {}
        for key in ('description', 'domain_fit'):
            value = re.sub(r'\s+', ' ', str(item.get(key) or '')).strip()[:240]
            if value and not _FACTUAL.search(value):
                if key == 'description':
                    venue.description = value
                else:
                    venue.notes['domain_fit'] = value


# =============================================================================
# Entry point
# =============================================================================

@dataclass
class RefreshResult:
    status: str                    # ok | partial | unavailable
    venues: list
    sources: dict                  # source -> SourceStatus
    dropped_expired: int = 0
    dropped_journals: int = 0
    dropped_off_topic: int = 0


def find_conferences(domain, today=None, relevance=None, with_descriptions=True):
    """
    Query every source, merge, drop expired / journal / off-topic venues, sort
    by deadline. relevance(query, texts) -> cosine similarities (the RAG
    pipeline's embedder); without it no topic filter is applied.
    """
    query = normalize_query(domain)
    today = today or date.today()

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix='conf-source') as pool:
        f_openalex, f_wikicfp, f_dblp = (pool.submit(search_openalex, query), pool.submit(search_wikicfp, query),
                                         pool.submit(search_dblp, query))
        openalex, s_openalex = f_openalex.result()
        wikicfp, s_wikicfp = f_wikicfp.result()
        dblp, s_dblp = f_dblp.result()
    sources = {'openalex': s_openalex, 'wikicfp': s_wikicfp, 'dblp': s_dblp}
    for name, s in sources.items():
        logger.info("Conference source %s for %r: %s (%d)%s", name, query, s.status, s.count,
                    f' - {s.detail}' if s.detail else '')

    venues = merge(wikicfp, [openalex, dblp])
    live = [v for v in venues if not v.expired(today)]
    expired = len(venues) - len(live)
    conferences = [v for v in live if not _JOURNAL.search(v.name)]
    journals = len(live) - len(conferences)
    if relevance and conferences:
        similarity = relevance(query, [v.name for v in conferences])
        kept = [v for v, s in zip(conferences, similarity) if s >= MIN_VENUE_SIMILARITY]
    else:
        kept = conferences
    off_topic = len(conferences) - len(kept)
    kept.sort(key=lambda v: (v.submission_deadline is None, v.submission_deadline or date.max, v.name))

    working = [s for s in sources.values() if s.status in ('ok', 'empty')]
    status = 'unavailable' if not working else ('ok' if len(working) == len(sources) else 'partial')
    # The LLM descriptions and the organisers' links are independent: run them together.
    describer = threading.Thread(target=describe, args=(kept, domain), daemon=True) \
        if kept and with_descriptions else None
    if describer:
        describer.start()
    add_organiser_links(kept)
    if describer:
        describer.join(timeout=30)
    return RefreshResult(status, kept, {k: asdict(v) for k, v in sources.items()}, expired, journals, off_topic)


def to_row(venue, domain, query):
    """public.conferences columns. `source` lists every source that contributed."""
    return {
        'external_id': venue.external_id,
        'acronym': venue.acronym,
        'name': venue.name,
        'domain': domain,
        'description': venue.description,
        'location': venue.location,
        'starts_on': venue.starts_on.isoformat() if venue.starts_on else None,
        'ends_on': venue.ends_on.isoformat() if venue.ends_on else None,
        'dates_text': venue.dates_text,
        'submission_deadline': venue.submission_deadline.isoformat() if venue.submission_deadline else None,
        'deadline_text': venue.deadline_text,
        'website': venue.website,
        'h_index': venue.h_index,
        'impact_factor': None,        # no source publishes it; never estimated
        'ranking': None,
        'is_indexed_scopus': None,
        'source': '+'.join(venue.sources),
        'raw': {
            'sources': venue.sources,
            'queries': [query],
            'merge_key': venue.key,
            **({'domain_fit': venue.notes['domain_fit']} if venue.notes.get('domain_fit') else {}),
            **({'description_source': 'llm'} if venue.description else {}),
        },
    }
