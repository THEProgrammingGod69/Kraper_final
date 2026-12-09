"""
Discovery endpoints: the idea check (recommender) and the journal finder.

    POST /api/recommendations/analyze   {"title", "description", "domain"?}  core/recommender.py
    POST /journals                      {"domain", "refresh"?}               core/journal_scraper.py
    GET  /go/wikicfp/<event id>         redirect to a call's own website   core/conference_scraper.py
"""

import logging
import threading
import time

from flask import Blueprint, jsonify, redirect, request

from core import conference_scraper, journal_scraper, recommender
from core.auth import require_auth
from core.rag_pipeline import get_rag_pipeline

logger = logging.getLogger(__name__)

recommendations_bp = Blueprint('recommendations', __name__)

TITLE_MAX, DESCRIPTION_MAX = 300, 4000
JOURNAL_CACHE_TTL = 24 * 3600
_journal_cache = {}            # query -> (fetched_at, result)
_journal_lock = threading.Lock()


@recommendations_bp.route('/api/recommendations/analyze', methods=['POST'])
@require_auth
def analyze_project():
    body = request.get_json(silent=True) or {}
    title = str(body.get('title') or '').strip()
    description = str(body.get('description') or body.get('abstract') or '').strip()
    domain = str(body.get('domain') or '').strip()
    if len(title) < 4:
        return jsonify({'error': 'Give the project a title (at least 4 characters).'}), 400
    if len(description.split()) < 8:
        return jsonify({'error': 'Describe the project in at least a sentence or two (8+ words).'}), 400
    started = time.monotonic()
    try:
        result = recommender.analyze(title[:TITLE_MAX], description[:DESCRIPTION_MAX], domain[:120],
                                     relevance=get_rag_pipeline().relevance)
    except Exception as e:
        logger.exception("Idea check failed: %s", e)
        return jsonify({'error': 'The idea check failed. Try again in a moment.'}), 500
    result['duration_ms'] = int((time.monotonic() - started) * 1000)
    return jsonify(result)


@recommendations_bp.route('/go/wikicfp/<int:event_id>', methods=['GET'])
def open_wikicfp_event(event_id):
    """
    Opens a conference or journal call's own website: the organisers' link
    posted on its WikiCFP page, looked up now (and cached) for rows whose link
    was not fetched during the search. Falls back to the WikiCFP page itself.
    A plain link (no auth headers): it only ever redirects to a link WikiCFP
    lists for that event, or to WikiCFP.
    """
    page = f'{conference_scraper.WIKICFP}/cfp/servlet/event.showcfp?eventid={event_id}'
    try:
        link = conference_scraper.resolve_link(event_id)
    except Exception as e:
        logger.info("WikiCFP event %s link lookup failed: %s", event_id, e)
        link = None
    return redirect(link or page, code=302)


@recommendations_bp.route('/journals', methods=['POST'])
@require_auth
def find_journals():
    body = request.get_json(silent=True) or {}
    domain = str(body.get('domain') or '').strip()
    query = journal_scraper.normalize_query(domain)
    if not query:
        return jsonify({'status': 'error', 'message': 'Missing domain', 'data': []}), 400
    now = time.time()
    with _journal_lock:
        hit = _journal_cache.get(query)
    if hit and now - hit[0] < JOURNAL_CACHE_TTL and not body.get('refresh'):
        return jsonify({**hit[1], 'cached': True})
    started = time.monotonic()
    try:
        result = journal_scraper.find_journals(domain, relevance=get_rag_pipeline().relevance)
    except Exception as e:
        logger.exception("Journal search for %r failed", query)
        return jsonify({'status': 'error', 'message': 'Journal search failed', 'data': []}), 500
    result['duration_ms'] = int((time.monotonic() - started) * 1000)
    if result['status'] == 'unavailable':
        return jsonify({**result, 'message': 'No journal source could be reached. Nothing is shown rather '
                                              'than guessed.'}), 503
    with _journal_lock:
        _journal_cache[query] = (now, result)
    return jsonify({**result, 'cached': False})
