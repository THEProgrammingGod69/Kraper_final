"""
Journal finder: real sources only, like the conference finder.

Every field comes from a source that published it; unknown is null, never
estimated. Sources, queried in parallel:

  a. OpenAlex /sources (type:journal): name, ISSN, homepage, publisher,
     h-index, 2-year mean citedness, open-access flag, APC.
  b. DOAJ journal search (open-access journals): homepage, publisher, APC,
     subjects and keywords.
  c. WikiCFP (BeautifulSoup): open calls for papers from journals (special
     issues), with their submission deadlines. Parsed with the conference
     finder's WikiCFP parser; rows naming a journal, transactions or special
     issue are kept.
  d. MDPI journal directory (BeautifulSoup): mdpi.com/about/journals, every
     MDPI journal with its page, matched to the topic by name.

Journals from several sources are merged on ISSN, else on the normalised
name. Journals whose name and scope are unrelated to the topic (MiniLM cosine
below MIN_SIMILARITY) are dropped.

Every journal gets a link that opens the journal itself: its homepage, else
its ISSN Portal record (which links to the publisher), else its DOAJ / MDPI
page.
"""

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from bs4 import BeautifulSoup

from core import conference_scraper as conf
from core.citations import Unavailable, get_json

logger = logging.getLogger(__name__)

OPENALEX_SOURCES = 'https://api.openalex.org/sources'
DOAJ_SEARCH = 'https://doaj.org/api/search/journals/{query}'
MDPI_JOURNALS = 'https://www.mdpi.com/about/journals'
MDPI = 'https://www.mdpi.com'
ISSN_PORTAL = 'https://portal.issn.org/resource/ISSN/{issn}'

JOURNAL_LIMIT = 25
CALL_LIMIT = 15
SOURCE_TIMEOUT = 12.0
MIN_SIMILARITY = 0.30            # name (+ scope) vs topic; journals' names are broader than conferences'
MDPI_MIN_SIMILARITY = 0.40       # MDPI is matched on its journal names alone
MDPI_TTL = 24 * 3600
# Embedding all ~577 MDPI names costs ~100 GFLOP: 1 s on a laptop, a minute on
# Render's 0.1 CPU. Shortlist by shared words first; embed only the shortlist.
MDPI_SHORTLIST = 16
_STOPWORDS = frozenset('and for the of in on to with a an journal international'.split())

_JOURNAL_CFP = re.compile(r'\bjournal\b|\btransactions\b|\bspecial issue\b|\bletters\b|\bmagazine\b', re.I)
_ISSN = re.compile(r'^\d{4}-\d{3}[\dXx]$')

_mdpi_cache = {'at': 0.0, 'journals': []}
_mdpi_lock = threading.Lock()


def normalize_query(domain):
    return conf.normalize_query(domain)


def name_key(name):
    text = re.sub(r'^the\s+', '', (name or '').lower())
    text = text.replace('&', ' and ')
    return re.sub(r'[^a-z0-9]+', '', text)


def _journal(name, **fields):
    row = {'name': name, 'publisher': None, 'issn': [], 'homepage': None, 'h_index': None,
           'mean_citedness_2y': None, 'works_count': None, 'open_access': None, 'apc_usd': None,
           'subjects': [], 'sources': {}}
    row.update(fields)
    return row


# =============================================================================
# a. OpenAlex
# =============================================================================

def search_openalex(query):
    try:
        data = get_json(OPENALEX_SOURCES, {
            'search': query, 'filter': 'type:journal', 'per_page': JOURNAL_LIMIT,
            'select': 'id,display_name,issn_l,issn,homepage_url,host_organization_name,summary_stats,'
                      'works_count,is_oa,apc_usd',
        })
    except Unavailable as e:
        return [], conf.SourceStatus('unavailable', detail=f'{e} (set OPENALEX_API_KEY)')
    except Exception as e:
        return [], conf.SourceStatus('failed', detail=str(e)[:200])
    out = []
    for s in (data or {}).get('results', []):
        stats = s.get('summary_stats') or {}
        citedness = stats.get('2yr_mean_citedness')
        out.append(_journal(
            s['display_name'],
            publisher=s.get('host_organization_name'),
            issn=[i for i in (s.get('issn') or ([s['issn_l']] if s.get('issn_l') else [])) if i],
            homepage=s.get('homepage_url'),
            h_index=stats.get('h_index'),
            mean_citedness_2y=round(citedness, 2) if isinstance(citedness, (int, float)) else None,
            works_count=s.get('works_count'),
            open_access=s.get('is_oa'),
            apc_usd=s.get('apc_usd'),
            sources={'openalex': s['id']},
        ))
    return out, conf.SourceStatus('ok' if out else 'empty', len(out))


# =============================================================================
# b. DOAJ
# =============================================================================

def search_doaj(query):
    try:
        response = conf._get(DOAJ_SEARCH.format(query=query.replace('/', ' ')), {'pageSize': 30},
                             timeout=SOURCE_TIMEOUT)
        response.raise_for_status()
        results = response.json().get('results', [])
    except Exception as e:
        return [], conf.SourceStatus('failed', detail=str(e)[:200])
    out = []
    for r in results:
        b = r.get('bibjson') or {}
        if not b.get('title'):
            continue
        apc = b.get('apc') or {}
        prices = [p.get('price') for p in apc.get('max') or [] if p.get('currency') == 'USD' and p.get('price')]
        homepage = (b.get('ref') or {}).get('journal')
        subjects = [s.get('term') for s in b.get('subject') or [] if s.get('term')]
        out.append(_journal(
            b['title'],
            publisher=(b.get('publisher') or {}).get('name'),
            issn=[i for i in (b.get('eissn'), b.get('pissn')) if i],
            homepage=homepage if homepage and homepage.startswith(('http://', 'https://')) else None,
            open_access=True,
            apc_usd=prices[0] if prices else (0 if apc.get('has_apc') is False else None),
            subjects=(subjects + [k for k in b.get('keywords') or []])[:8],
            sources={'doaj': f"https://doaj.org/toc/{b.get('eissn') or b.get('pissn')}"
                     if (b.get('eissn') or b.get('pissn')) else 'https://doaj.org'},
        ))
    return out, conf.SourceStatus('ok' if out else 'empty', len(out))


# =============================================================================
# c. WikiCFP journal calls for papers (BeautifulSoup)
# =============================================================================

def search_wikicfp_calls(query, today=None):
    """Open journal calls (special issues) with a deadline still ahead."""
    today = today or date.today()
    venues, status = conf.search_wikicfp(query)
    if status.status not in ('ok', 'empty') and not venues:
        return [], status
    calls = [v for v in venues if _JOURNAL_CFP.search(v.name) and not v.expired(today)]
    rows = [{
        'name': v.name, 'acronym': v.acronym,
        'submission_deadline': v.submission_deadline.isoformat() if v.submission_deadline else None,
        'deadline_text': v.deadline_text,
        'website': v.website,
        'wikicfp_id': v.sources['wikicfp']['id'],
        'wikicfp_url': v.sources['wikicfp']['url'],
    } for v in calls]
    rows.sort(key=lambda r: (r['submission_deadline'] is None, r['submission_deadline'] or '9999', r['name']))
    return rows[:CALL_LIMIT], conf.SourceStatus('ok' if rows else 'empty', len(rows), status.detail)


# =============================================================================
# d. MDPI journal directory (BeautifulSoup)
# =============================================================================

def parse_mdpi_directory(html):
    """[(name, url)] of every journal on mdpi.com/about/journals."""
    soup = BeautifulSoup(html, 'html.parser')
    seen, out = set(), []
    for a in soup.select('a[href^="/journal/"]'):
        slug = a['href'].split('/')[2] if a['href'].count('/') >= 2 else ''
        name = re.sub(r'\s+', ' ', a.get_text(' ', strip=True))
        if not slug or not name or len(name) < 3 or slug in seen or name.lower() in ('journals', 'all journals'):
            continue
        seen.add(slug)
        out.append((name, f'{MDPI}/journal/{slug}'))
    return out


def mdpi_directory():
    with _mdpi_lock:
        if _mdpi_cache['journals'] and time.time() - _mdpi_cache['at'] < MDPI_TTL:
            return _mdpi_cache['journals']
    response = conf._get(MDPI_JOURNALS, timeout=SOURCE_TIMEOUT)
    response.raise_for_status()
    journals = parse_mdpi_directory(response.text)
    if journals:
        with _mdpi_lock:
            _mdpi_cache.update(at=time.time(), journals=journals)
    return journals


def _stems(text):
    """Content words cut to five letters, so robot/robotics and imaging/image meet."""
    return {w[:5] for w in re.findall(r'[a-z]+', text.lower()) if len(w) > 2 and w not in _STOPWORDS}


def mdpi_shortlist(query, directory, limit=MDPI_SHORTLIST):
    """Directory entries sharing a word stem with the topic, most shared first."""
    want = _stems(query)
    scored = [(len(want & _stems(name)), i) for i, (name, _) in enumerate(directory)]
    return [directory[i] for score, i in sorted(scored, key=lambda x: (-x[0], x[1])) if score][:limit]


def search_mdpi(query, relevance=None):
    try:
        directory = mdpi_directory()
    except Exception as e:
        return [], conf.SourceStatus('failed', detail=str(e)[:200])
    if not directory:
        return [], conf.SourceStatus('empty', detail='directory page had no journal links')
    shortlist = mdpi_shortlist(query, directory)
    if relevance is None or not shortlist:
        hits = shortlist[:8]
    else:
        sims = relevance(query, [n for n, _ in shortlist])
        hits = [(n, u) for (n, u), s in sorted(zip(shortlist, sims), key=lambda x: -x[1])
                if s >= MDPI_MIN_SIMILARITY][:8]
    out = [_journal(n, publisher='MDPI', homepage=u, open_access=True, sources={'mdpi': u}) for n, u in hits]
    return out, conf.SourceStatus('ok' if out else 'empty', len(out))


# =============================================================================
# Merge and entry point
# =============================================================================

def merge(lists):
    """Journals from several sources -> one row each, joined on ISSN, else name."""
    rows, by_issn, by_name = [], {}, {}
    for journal in (j for lst in lists for j in lst):
        issns = [i.upper() for i in journal['issn'] if _ISSN.match(i)]
        target = next((by_issn[i] for i in issns if i in by_issn), None) or by_name.get(name_key(journal['name']))
        if target is None:
            target = dict(journal, issn=list(issns), subjects=list(journal['subjects']), sources=dict(journal['sources']))
            rows.append(target)
        else:
            for k in ('publisher', 'homepage', 'h_index', 'mean_citedness_2y', 'works_count', 'open_access', 'apc_usd'):
                if target.get(k) is None and journal.get(k) is not None:
                    target[k] = journal[k]
            target['issn'] += [i for i in issns if i not in target['issn']]
            target['subjects'] += [s for s in journal['subjects'] if s not in target['subjects']]
            target['sources'].update(journal['sources'])
        for i in target['issn']:
            by_issn[i] = target
        by_name[name_key(target['name'])] = target
    return rows


def link_for(journal):
    """The address that opens the journal itself."""
    if journal.get('homepage'):
        return journal['homepage']
    if journal.get('issn'):
        return ISSN_PORTAL.format(issn=journal['issn'][0])
    return journal['sources'].get('mdpi') or journal['sources'].get('doaj')


def find_journals(domain, relevance=None, today=None):
    query = normalize_query(domain)
    jobs = {
        'openalex': lambda: search_openalex(query),
        'doaj': lambda: search_doaj(query),
        'wikicfp': lambda: search_wikicfp_calls(query, today),
        'mdpi': lambda: search_mdpi(query, relevance),
    }
    results, sources = {}, {}
    with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix='journals') as pool:
        futures = {name: pool.submit(job) for name, job in jobs.items()}
        for name, fut in futures.items():
            try:
                results[name], status = fut.result(timeout=SOURCE_TIMEOUT + 8)
            except Exception as e:
                results[name], status = [], conf.SourceStatus('failed', detail=str(e)[:200] or 'timed out')
            sources[name] = {'status': status.status, 'count': status.count, 'detail': status.detail}
            logger.info("Journal source %s for %r: %s (%d)", name, query, status.status, status.count)

    journals = merge([results['openalex'], results['doaj'], results['mdpi']])
    dropped = 0
    if relevance and journals:
        sims = relevance(query, [f"{j['name']}. {', '.join(j['subjects'][:3])}" for j in journals])
        kept = []
        for j, s in zip(journals, sims):
            j['relevance'] = round(float(s), 3)
            if s >= MIN_SIMILARITY or 'mdpi' in j['sources']:
                kept.append(j)
        dropped = len(journals) - len(kept)
        journals = kept
    for j in journals:
        j['link'] = link_for(j)
    journals.sort(key=lambda j: (j['h_index'] is None, -(j['h_index'] or 0), -(j.get('relevance') or 0)))

    calls = results['wikicfp']
    if relevance and calls:
        # WikiCFP categories collect catch-all journals that tag every topic.
        sims = relevance(query, [c['name'] for c in calls])
        calls = [c for c, s in zip(calls, sims) if s >= conf.MIN_VENUE_SIMILARITY]
    working = [s for s in sources.values() if s['status'] in ('ok', 'empty')]
    status = 'unavailable' if not working else ('ok' if len(working) == len(sources) else 'partial')
    return {'status': status, 'query': query, 'journals': journals[:JOURNAL_LIMIT], 'calls': calls,
            'sources': sources, 'dropped_off_topic': dropped}
