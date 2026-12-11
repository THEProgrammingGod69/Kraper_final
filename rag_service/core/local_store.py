"""
Local JSON storage backend (guest mode: no Supabase configured).

Same functions and semantics as core/db_supabase.py, so core/db.py can swap
one for the other. Each paper is one JSON file:

    <LOCAL_STORE_PATH>/users/<user_id>/<paper_id>.json

holding the paper row, its authors, sections, references and originality
reports. Ownership is the folder: a paper is only ever looked up inside the
caller's own folder, so another user's id finds nothing (PaperNotFound).

Writes are atomic (temp file + replace) under one process-wide lock. On
Render's free plan the disk is ephemeral: papers survive until the service
restarts. Configure Supabase for durable storage.
"""

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.sections import SECTION_KEYS, SECTION_ORDER
from config.settings import settings
from core.db_errors import PaperLimitError, PaperNotFound  # noqa: F401  (re-exported)

logger = logging.getLogger(__name__)

MAX_PAPERS_PER_USER = 50
MAX_REPORTS_KEPT = 10
ERROR_MESSAGE_MAX = 2000

_lock = threading.RLock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _root() -> Path:
    return Path(settings.LOCAL_STORE_PATH)


def _user_dir(user_id) -> Path:
    if not user_id:
        raise ValueError('user_id is required')
    uuid.UUID(str(user_id))  # never build a path from anything but a uuid
    return _root() / 'users' / str(user_id)


def _paper_path(user_id, paper_id) -> Path:
    try:
        uuid.UUID(str(paper_id))
    except ValueError:
        raise PaperNotFound(paper_id)
    return _user_dir(user_id) / f'{paper_id}.json'


def _write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def _load(user_id, paper_id):
    path = _paper_path(user_id, paper_id)
    if not path.exists():
        raise PaperNotFound(paper_id)
    return json.loads(path.read_text(encoding='utf-8'))


class _Edit:
    """with _Edit(user, paper) as doc: ... -> loads, lets you mutate, saves."""

    def __init__(self, user_id, paper_id):
        self.user_id, self.paper_id = user_id, paper_id

    def __enter__(self):
        _lock.acquire()
        try:
            self.doc = _load(self.user_id, self.paper_id)
        except Exception:
            _lock.release()
            raise
        return self.doc

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.doc['paper']['updated_at'] = _now()
                _write(_paper_path(self.user_id, self.paper_id), self.doc)
        finally:
            _lock.release()
        return False


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


# ----------------------------------------------------------------- papers

def create_paper(user_id, questionnaire) -> str:
    with _lock:
        folder = _user_dir(user_id)
        if folder.exists() and len(list(folder.glob('*.json'))) >= MAX_PAPERS_PER_USER:
            raise PaperLimitError(f'Guest accounts can keep up to {MAX_PAPERS_PER_USER} papers. Delete one first.')
        paper_id = str(uuid.uuid4())
        topic = _clean(questionnaire.get('research_topic'))
        mode = str(questionnaire.get('formatting_mode') or '').upper()
        now = _now()
        _write(_paper_path(user_id, paper_id), {
            'paper': {
                'id': paper_id, 'user_id': str(user_id), 'title': topic or 'Untitled Paper',
                'domain': _clean(questionnaire.get('domain')), 'research_topic': topic,
                'formatting_mode': mode if mode in ('IEEE', 'SPRINGER') else 'IEEE', 'status': 'draft', 'created_at': now, 'updated_at': now,
                'last_generated_at': None, 'generation_metadata': {},
            },
            'questionnaire': {k: v for k, v in questionnaire.items() if k != 'expanded'},
            'authors': [], 'sections': [], 'references': [], 'assets': [], 'reports': [],
        })
        return paper_id


def list_papers(user_id):
    folder = _user_dir(user_id)
    if not folder.exists():
        return []
    out = []
    for path in folder.glob('*.json'):
        try:
            doc = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        p = dict(doc['paper'])
        meta = p.pop('generation_metadata', None) or {}
        p.pop('user_id', None)
        p['originality'] = meta.get('originality')
        out.append(p)
    return sorted(out, key=lambda p: p.get('updated_at') or '', reverse=True)


def delete_paper(user_id, paper_id):
    with _lock:
        path = _paper_path(user_id, paper_id)
        if not path.exists():
            raise PaperNotFound(paper_id)
        path.unlink()


def upsert_paper_authors(user_id, paper_id, authors):
    rows = []
    for author in authors or []:
        name = _clean(author.get('name'))
        if not name:
            continue
        rows.append({
            'position': len(rows), 'name': name, 'email': _clean(author.get('email')),
            'department': _clean(author.get('department')), 'institution': _clean(author.get('institution')),
            'orcid': _clean(author.get('orcid')), 'is_corresponding': bool(author.get('is_corresponding', False)),
        })
    with _Edit(user_id, paper_id) as doc:
        doc['authors'] = rows


def upsert_section(user_id, paper_id, section_key, heading, display_order, content,
                   status, model, provider, tokens_used, generation_error=None):
    if section_key not in SECTION_ORDER:
        raise ValueError(f'unknown section_key {section_key!r}; expected one of {SECTION_KEYS}')
    row = {
        'id': None, 'section_key': section_key, 'heading': heading, 'display_order': display_order,
        'content': content, 'latex_content': None, 'status': status, 'generated_by_model': model,
        'generated_by_provider': provider, 'tokens_used': tokens_used,
        'generation_error': generation_error[:ERROR_MESSAGE_MAX] if generation_error else None,
    }
    with _Edit(user_id, paper_id) as doc:
        existing = next((s for s in doc['sections'] if s['section_key'] == section_key), None)
        if existing:
            row['id'] = existing.get('id')
            existing.update(row)
        else:
            row['id'] = str(uuid.uuid4())
            doc['sections'].append(row)
        doc['sections'].sort(key=lambda s: s['display_order'])


def _set_section_field(user_id, paper_id, section_key, field, value, status=None):
    if section_key not in SECTION_ORDER:
        raise ValueError(f'unknown section_key {section_key!r}')
    with _Edit(user_id, paper_id) as doc:
        for s in doc['sections']:
            if s['section_key'] == section_key:
                s[field] = value
                if status:
                    s['status'] = status
                return


def update_section_content(user_id, paper_id, section_key, content, status=None):
    _set_section_field(user_id, paper_id, section_key, 'content', content, status)


def update_section_latex(user_id, paper_id, section_key, latex):
    _set_section_field(user_id, paper_id, section_key, 'latex_content', latex)


def load_paper_bundle(user_id, paper_id):
    doc = _load(user_id, paper_id)
    p = doc['paper']
    return {
        'paper': {k: p.get(k) for k in ('id', 'title', 'domain', 'research_topic', 'formatting_mode', 'status')},
        'authors': doc.get('authors', []),
        'sections': doc.get('sections', []),
        'references': doc.get('references', []),
        'assets': doc.get('assets', []),
    }


def get_paper_row(user_id, paper_id):
    doc = _load(user_id, paper_id)
    p = dict(doc['paper'])
    p.pop('user_id', None)
    return p


def generation_metadata(user_id, paper_id):
    return _load(user_id, paper_id)['paper'].get('generation_metadata') or {}


def insert_plagiarism_report(user_id, paper_id, report):
    with _Edit(user_id, paper_id) as doc:
        doc['reports'].append(report)
        doc['reports'] = doc['reports'][-MAX_REPORTS_KEPT:]


def latest_plagiarism_report(user_id, paper_id):
    reports = _load(user_id, paper_id).get('reports') or []
    return reports[-1] if reports else None


def signed_asset_url(user_id, storage_path, expires_in=3600):
    return None  # figure uploads need Supabase Storage


def replace_paper_references(user_id, paper_id, rows):
    with _Edit(user_id, paper_id) as doc:
        doc['references'] = [dict(r) for r in rows]


def mark_paper_status(user_id, paper_id, status):
    with _Edit(user_id, paper_id) as doc:
        doc['paper']['status'] = status
        if status == 'generated':
            doc['paper']['last_generated_at'] = _now()


def set_formatting_mode(user_id, paper_id, mode):
    if mode not in ('IEEE', 'SPRINGER', 'ACM', 'ELSEVIER'):
        raise ValueError(f'invalid formatting mode {mode!r}')
    with _Edit(user_id, paper_id) as doc:
        doc['paper']['formatting_mode'] = mode


def set_paper_title(user_id, paper_id, title):
    title = (title or '').strip()
    if not title or len(title) > 500:
        raise ValueError('title must be 1-500 characters')
    with _Edit(user_id, paper_id) as doc:
        doc['paper']['title'] = title


def set_generation_metadata(user_id, paper_id, metadata):
    if not isinstance(metadata, dict):
        raise ValueError('metadata must be a dict')
    with _Edit(user_id, paper_id) as doc:
        doc['paper']['generation_metadata'] = metadata


def merge_generation_metadata(user_id, paper_id, patch):
    with _Edit(user_id, paper_id) as doc:
        meta = doc['paper'].get('generation_metadata') or {}
        meta.update(patch)
        doc['paper']['generation_metadata'] = meta


def log_generation_event(user_id, paper_id, kind, section_key, model, provider,
                         prompt_tokens, completion_tokens, duration_ms, success, error_message):
    """Best effort, append-only log (data/local_store/events.jsonl)."""
    try:
        with _lock:
            path = _root() / 'events.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps({
                    'at': _now(), 'user_id': str(user_id), 'paper_id': paper_id, 'kind': kind,
                    'section_key': section_key, 'model': model, 'provider': provider,
                    'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
                    'duration_ms': duration_ms, 'success': bool(success),
                    'error': error_message[:ERROR_MESSAGE_MAX] if error_message else None,
                }) + '\n')
    except Exception:
        logger.exception("Failed to log generation event")


def check_quota(user_id, kind) -> bool:
    return True


# ------------------------------------------------------------ conferences

def _conf_path():
    return _root() / 'conferences.json'


def _conf_load():
    path = _conf_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def upsert_conferences(rows):
    if not rows:
        return
    with _lock:
        store = _conf_load()
        now = _now()
        for row in rows:
            old = store.get(row['external_id']) or {}
            raw = row.get('raw') or {}
            raw['queries'] = sorted(set((old.get('raw') or {}).get('queries') or []) | set(raw.get('queries') or []))
            row['raw'] = raw
            for k in ('website', 'description'):
                if not row.get(k) and old.get(k):
                    row[k] = old[k]
            row['id'] = old.get('id') or str(uuid.uuid4())
            row['fetched_at'] = now
            store[row['external_id']] = row
        _write(_conf_path(), store)


def untag_conferences(query, keep_external_ids):
    with _lock:
        store = _conf_load()
        for ext, row in store.items():
            if ext in keep_external_ids:
                continue
            raw = row.get('raw') or {}
            if query in (raw.get('queries') or []):
                raw['queries'] = [q for q in raw['queries'] if q != query]
        _write(_conf_path(), store)


def list_conferences(query, today):
    day = today.isoformat()
    rows = [r for r in _conf_load().values() if query in ((r.get('raw') or {}).get('queries') or [])]
    rows = [r for r in rows
            if (not r.get('submission_deadline') or r['submission_deadline'] >= day)
            and (not r.get('ends_on') or r['ends_on'] >= day)]
    return sorted(rows, key=lambda r: (r.get('submission_deadline') is None, r.get('submission_deadline') or '', r.get('name') or ''))


def conferences_fetched_at(query):
    times = [r['fetched_at'] for r in _conf_load().values()
             if query in ((r.get('raw') or {}).get('queries') or []) and r.get('fetched_at')]
    return datetime.fromisoformat(max(times)) if times else None
