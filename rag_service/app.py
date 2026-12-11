"""
Flask API for Python RAG Service

Exposes endpoints for:
- Health check (/health, and /health/rag for retrieval)
- Full Paper Generation (Server-Sent Events, or JSON with ?stream=false)
- Conference search
- Originality (plagiarism) check of a saved paper
- Model II de-plagiarization of a saved paper (detect -> rewrite -> verify)
- Paper library (list / read / edit / delete)
- Project recommendations (blueprint in recommendations_api.py)

Called directly by the Next.js frontend.
"""

import hashlib
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config.log import configure_logging

# Logging must be configured before settings load, so a config error is printed
# through the same stdout handler Render captures.
configure_logging()

from flask import Flask, Response, g, request, jsonify, send_from_directory
from flask_cors import CORS

from config.settings import settings
from core import db, formatting, latex_import, plagiarism
from config.sections import SECTIONS_BY_KEY
from core.auth import require_auth, resolve_mode
from core.llm_client import get_rewriter_client
from core.originality import run_originality_pass
from core import conference_scraper
from core.embeddings import release_memory, runtime_info
from core.generation import GenerationRun
from core.input_expansion import expand_questionnaire
from core.rag_pipeline import get_rag_pipeline
from core.figures import flowchart
from core.typeset.document import render_pdf
from recommendations_api import recommendations_bp

logger = logging.getLogger("app")

# Initialize Flask app
app = Flask(__name__)
# Explicit origin allowlist (config rejects "*"). Auth is a Bearer header, not
# cookies, so credentialed CORS is not needed and stays off.
CORS(app, resources={r"/*": {"origins": settings.CORS_ALLOWED_ORIGINS}}, supports_credentials=False)
app.register_blueprint(recommendations_bp)

logger.info("Python RAG service initialization (env=%s)", settings.FLASK_ENV)
logger.info("CORS allowed origins: %s", ", ".join(settings.CORS_ALLOWED_ORIGINS))
# Probe JWKS now so the active verification path (jwks / hs256) is in the boot log.
resolve_mode()

# Initialize RAG pipeline
try:
    rag_pipeline = get_rag_pipeline()
except Exception:
    logger.exception("Failed to initialize RAG pipeline")
    sys.exit(1)

# Boot-time LLM check (settings.LLM_STARTUP_CHECK): one single-token request per
# distinct model connection, on a background thread so boot is not delayed. The
# outcome is logged and reported by /health.
llm_check = {'status': 'pending' if settings.LLM_STARTUP_CHECK else 'disabled'}


def _run_llm_check():
    results, seen = {}, {}
    for role, client in (('generator', rag_pipeline.llm_client), ('rewriter', get_rewriter_client())):
        info = client.get_provider_info()
        conn = (info['provider'], info['model'], info['base_url'], getattr(getattr(client, 'client', None), 'api_key', None))
        if conn not in seen:
            seen[conn] = client.probe()
        r = results[role] = seen[conn]
        if r['ok']:
            logger.info("LLM check (%s): OK, %s %s answered in %dms", role, r['provider'], r['model'], r['ms'])
        else:
            logger.error("LLM check (%s): FAILED, %s %s: %s", role, r['provider'], r['model'], r['error'])
    status = 'ok' if all(r['ok'] for r in results.values()) else 'failed'
    generator = rag_pipeline.llm_client
    if getattr(generator, 'fallback_model', None):
        r = results['fallback'] = generator.probe(generator.fallback_model)
        logger.log(logging.INFO if r['ok'] else logging.ERROR, "LLM check (fallback): %s, %s %s%s",
                   'OK' if r['ok'] else 'FAILED', r['provider'], r['model'], '' if r['ok'] else f": {r['error']}")
    llm_check.update(results, status=status)
    _log_available_models(generator)


def _log_available_models(client):
    """One line listing the provider's chat models, to pick MODEL_NAME / LLM_FALLBACK_MODEL from."""
    if getattr(client, 'provider', 'mock') == 'mock':
        return
    try:
        ids = sorted(m.id for m in client.client.with_options(timeout=15.0).models.list())
    except Exception as e:
        logger.info("Provider model list unavailable: %s", e)
        return
    families = ('llama', 'gpt-4o', 'gpt-4.1', 'gemini', 'qwen', 'mistral', 'claude', 'deepseek')
    shown = [i for i in ids if any(f in i.lower() for f in families)]
    logger.info("Provider offers %d models; chat families: %s", len(ids), ', '.join(shown[:60]))


def _warm_up():
    """Background boot work: LLM check, then load the detector so the first paper does not pay for it."""
    if settings.LLM_STARTUP_CHECK:
        _run_llm_check()
    try:
        started = time.monotonic()
        plagiarism.get_checker(rag_pipeline)
        logger.info("Detector ready in %.1fs", time.monotonic() - started)
    except Exception:
        logger.exception("Detector warm-up failed (it will retry on first use)")


# The warm-up runs in the process that serves requests, started by its first
# request (Render's health check arrives seconds after boot). It must not start
# at import: under `gunicorn --preload` (Render's default GUNICORN_CMD_ARGS) the
# module is imported in the master, which then forks the worker. A thread does
# not survive a fork, but any lock it held at that instant does, held forever:
# the rewriter-client lock taken mid-check left every /health in the worker
# blocked, and the deploy failed its health checks. The start command now also
# turns preload off; this guard keeps the app safe if it is ever turned back on.
_warm_up_pid = None
_warm_up_lock = threading.Lock()


@app.before_request
def _start_warm_up():
    global _warm_up_pid
    if _warm_up_pid == os.getpid():
        return
    with _warm_up_lock:
        if _warm_up_pid == os.getpid():
            return
        _warm_up_pid = os.getpid()
    threading.Thread(target=_warm_up, name='warm-up', daemon=True).start()


@app.teardown_request
def _trim_after_post(_exc):
    """Searches and paper runs parse large JSON and HTML: hand the freed pages back (512MB box)."""
    if request.method == 'POST':
        release_memory()


def _pipeline_info():
    # Read from settings, not get_rewriter_client(): /health must answer without
    # taking a lock or building a client (both values are what that client uses).
    return {
        'generator': {'provider': rag_pipeline.llm_client.provider, 'model': rag_pipeline.llm_client.model_name},
        'rewriter': {'provider': settings.deplag_provider, 'model': settings.deplag_model},
        'detector': {
            'checker': plagiarism.CHECKER_VERSION,
            'embedding_model': settings.EMBEDDING_MODEL,
            'cross_encoder': None if settings.PLAGIARISM_CROSS_ENCODER.lower() == 'none' else settings.PLAGIARISM_CROSS_ENCODER,
        },
        'auto_deplagiarize': settings.AUTO_DEPLAGIARIZE,
        'target_flagged': settings.DEPLAG_TARGET_FLAGGED,
        'max_rounds': settings.DEPLAG_MAX_ROUNDS,
    }


@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({
        'status': 'healthy',
        'service': 'python-rag-service',
        'llm_provider': rag_pipeline.llm_client.provider,
        'model': rag_pipeline.llm_client.model_name,
        'auth_mode': resolve_mode() or 'unresolved',
        'storage': settings.storage_mode,
        'pipeline': _pipeline_info(),
        'llm_check': llm_check,
        'runtime': runtime_info(),
    }), 200


@app.route('/config', methods=['GET'])
def public_config():
    """What the frontend needs to know before anything else: sign-in or guest, and the pipeline."""
    status = rag_pipeline.rag_status()
    return jsonify({
        'auth': 'supabase' if settings.storage_mode == 'supabase' else 'guest',
        'demo': rag_pipeline.llm_client.provider == 'mock',
        'pipeline': _pipeline_info(),
        'corpus': {
            'chunks': status.get('chunk_count', 0),
            'papers': (status.get('index_meta') or {}).get('pdf_count'),
            'retrieval_live': status.get('retrieval_live', False),
        },
    }), 200


@app.route('/health/rag', methods=['GET'])
def health_rag():
    """
    Is retrieval actually on? Runs one real similarity search. 200 when live,
    503 otherwise, so an uptime monitor can alert on it.
    """
    status = rag_pipeline.rag_status()
    return jsonify(status), 200 if status['retrieval_live'] else 503


# ------------------------------------------------------------------ frontend
# On Render the Next.js static export (frontend/out) is built into the same
# service and served from here, so the browser talks to one origin: no API URL
# to wire up and no CORS. API routes are registered explicitly and win over the
# catch-all below; pages use trailing slashes (/studio/, /paper/?id=...).
FRONTEND_DIST = Path(os.environ.get('FRONTEND_DIST') or Path(__file__).resolve().parent.parent / 'frontend' / 'out')
SERVE_FRONTEND = (FRONTEND_DIST / 'index.html').is_file()
logger.info("Frontend: %s", f"serving {FRONTEND_DIST}" if SERVE_FRONTEND else "not built (API only)")


@app.route('/', methods=['GET'])
def root():
    if SERVE_FRONTEND:
        return send_from_directory(FRONTEND_DIST, 'index.html')
    return jsonify({'status': 'running', 'message': 'Kraper RAG Service'}), 200


@app.route('/<path:path>', methods=['GET'])
def frontend_files(path):
    if not SERVE_FRONTEND:
        return jsonify({'error': 'NotFound', 'message': 'Not found'}), 404
    target = (FRONTEND_DIST / path).resolve()
    if FRONTEND_DIST.resolve() not in target.parents and target != FRONTEND_DIST.resolve():
        return jsonify({'error': 'NotFound', 'message': 'Not found'}), 404
    if target.is_dir() and (target / 'index.html').is_file():
        return send_from_directory(target, 'index.html')
    if target.is_file():
        resp = send_from_directory(FRONTEND_DIST, path)
        if path.startswith('_next/static/'):
            resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return resp
    if (FRONTEND_DIST / f'{path}.html').is_file():
        return send_from_directory(FRONTEND_DIST, f'{path}.html')
    # Next 16 segment prefetches ask for a/__next.a.__PAGE__.txt; the export writes a/__next.a/__PAGE__.txt.
    segment = path[:-len('.__PAGE__.txt')] + '/__PAGE__.txt' if path.endswith('.__PAGE__.txt') else None
    if segment and (FRONTEND_DIST / segment).is_file():
        return send_from_directory(FRONTEND_DIST, segment)
    return send_from_directory(FRONTEND_DIST, '404.html'), 404


@app.route('/expand', methods=['POST'])
def expand():
    """
    Expand the 3-step questionnaire into the structured fields the section
    prompts use, so the user can review/edit them before generating.
    Returns: { fields: {...}, removed: [{field, sentence, unsupported}] }
    """
    try:
        answers = request.get_json()
        if not answers or not answers.get('research_topic'):
            return jsonify({'error': 'InvalidRequest', 'message': 'Missing research_topic'}), 400

        logger.info("Received expansion request for: %s", answers.get('research_topic'))
        return jsonify(expand_questionnaire(answers)), 200

    except Exception as e:
        logger.exception("Error in /expand: %s", e)
        return jsonify({'error': 'ExpansionError', 'message': str(e)}), 500


@app.route('/generate', methods=['POST'])
@require_auth
def generate_paper():
    """
    Generate FULL research paper endpoint. Requires a Supabase access token.

    Accepts the 3-step form answers plus an optional `expanded` object (the
    reviewed output of /expand). Without it, expansion runs here first. The
    legacy 29-field payload is still accepted and used as-is.

    Default response is a Server-Sent Events stream (see core/generation.py):
      event: start  -> {paper_id, total}
      (message)     -> {section_key, status, completed, total, heading, content|error}
                       one per completed section
      event: done   -> the legacy JSON result + {paper_id, status, failed_sections}
      event: error  -> {error, message, paper_id}
    ?stream=false returns the legacy JSON body instead, once everything is done.

    Every section is saved as soon as it completes; the run keeps going (and
    saving) even if the client disconnects.
    """
    user_id = g.user_id
    stream = request.args.get('stream', 'true').lower() not in ('false', '0', 'no')
    questionnaire = request.get_json(silent=True)

    if not questionnaire or 'domain' not in questionnaire:
        return jsonify({
            'error': 'InvalidRequest',
            'message': 'Missing domain or questionnaire data'
        }), 400

    if not db.check_quota(user_id, 'full_paper'):
        return jsonify({
            'error': 'QuotaExceeded',
            'message': 'You have used all paper generations in your plan for this month.'
        }), 429

    try:
        paper_id = db.create_paper(user_id, questionnaire)
    except db.PaperLimitError as e:
        return jsonify({'error': 'PaperLimitReached', 'message': str(e)}), 429

    logger.info("Received paper generation request for: %s (paper %s, stream=%s)",
                questionnaire.get('research_topic'), paper_id, stream)

    run = GenerationRun(rag_pipeline, user_id, paper_id, questionnaire).start()

    if not stream:
        return _generation_json(run)

    return Response(
        _generation_sse(run),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


def _generation_sse(run):
    for item in run.iter_events(heartbeat=15):
        if item is None:
            yield ': keepalive\n\n'
            continue
        name, data = item
        payload = json.dumps(data)
        # Section progress uses the default "message" event so a plain
        # EventSource.onmessage handler sees it; the rest are named.
        if name == 'section':
            yield f'data: {payload}\n\n'
        else:
            yield f'event: {name}\ndata: {payload}\n\n'


def _generation_json(run):
    """The pre-streaming response shape, for ?stream=false."""
    for name, data in run.iter_events():
        if name == 'error':
            return jsonify(data), 500
        if name == 'done':
            if data['failed_sections']:
                return jsonify({
                    'error': 'GenerationError',
                    'message': f"{len(data['failed_sections'])} section(s) failed: "
                               f"{', '.join(data['failed_sections'])}. Completed sections were saved.",
                    'paper_id': data['paper_id'],
                    'failed_sections': data['failed_sections'],
                }), 500
            return jsonify(data), 200


@app.route('/papers/<paper_id>/format', methods=['POST'])
@require_auth
def format_paper(paper_id):
    """
    Render a saved paper to LaTeX on the server (the single source of truth).

    Body (optional): {"mode": "IEEE"}; defaults to the paper's formatting_mode.
    Returns {latex, mode, figures: [{latex_path, file_name, url}], warnings, stats}.
    Each section's fragment is also stored in paper_sections.latex_content.
    No docx_url/pdf_url yet: producing those needs a TeX toolchain on the server.
    """
    try:
        uuid.UUID(paper_id)
    except ValueError:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404

    try:
        bundle = db.load_paper_bundle(g.user_id, paper_id)
    except db.PaperNotFound:
        # Same answer for "missing" and "someone else's": no existence leak.
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404

    body = request.get_json(silent=True) or {}
    mode = str(body.get('mode') or bundle['paper'].get('formatting_mode') or 'IEEE').upper()
    try:
        template = formatting.get_template(mode)
    except formatting.UnsupportedFormat as e:
        return jsonify({'error': 'FormatNotSupported', 'message': str(e),
                        'supported': list(formatting.TEMPLATES)}), 501
    except ValueError as e:
        return jsonify({'error': 'InvalidRequest', 'message': str(e)}), 400

    figures = (db.generation_metadata(g.user_id, paper_id).get('figures') or {}).get('items') or []
    rendered = template.render(formatting.PaperBundle(**bundle, figures=figures))

    # Persist per-section LaTeX only where it changed: every change to
    # latex_content bumps the section's version history.
    stored = {s['section_key']: s.get('latex_content') for s in bundle['sections']}
    for key, fragment in rendered.sections.items():
        if key in stored and stored[key] != fragment:
            db.update_section_latex(g.user_id, paper_id, key, fragment)

    figures = []
    for fig in rendered.figures:
        try:
            url = db.signed_asset_url(g.user_id, fig['storage_path'])
        except Exception as e:
            logger.warning("No signed URL for asset %s: %s", fig['asset_id'], e)
            url = None
        figures.append({'latex_path': fig['latex_path'], 'file_name': fig['file_name'], 'url': url})

    return jsonify({
        'latex': rendered.latex,
        'mode': mode,
        'figures': figures,
        'warnings': rendered.warnings,
        'stats': rendered.stats,
    }), 200


def _elapsed_ms(start):
    return int((time.monotonic() - start) * 1000)


def _valid_paper_id(paper_id):
    try:
        uuid.UUID(paper_id)
        return True
    except ValueError:
        return False


@app.route('/papers/<paper_id>/plagiarism', methods=['POST'])
@require_auth
def check_plagiarism(paper_id):
    """
    Run the originality check on the saved paper (core/plagiarism.py) and store
    the report. Checks what is saved in paper_sections, so edits saved since
    generation are what gets checked. Returns the report.
    """
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        bundle = db.load_paper_bundle(g.user_id, paper_id)
        metadata = db.generation_metadata(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404

    if not any((s.get('content') or '').strip() for s in bundle['sections']):
        return jsonify({'error': 'NothingToCheck', 'message': 'This paper has no generated text yet.'}), 400

    started = time.monotonic()
    try:
        report = plagiarism.get_checker(rag_pipeline).check(
            bundle['sections'], bundle['references'], metadata.get('literature') or [])
    except Exception as e:
        logger.exception("Plagiarism check of paper %s failed", paper_id)
        db.log_generation_event(g.user_id, paper_id, 'plagiarism_check', None, None, None,
                                None, None, _elapsed_ms(started), False, str(e))
        return jsonify({'error': 'CheckFailed', 'message': 'The originality check failed.'}), 500

    db.log_generation_event(g.user_id, paper_id, 'plagiarism_check', None, None, None,
                            None, None, _elapsed_ms(started), True, None)
    try:
        db.insert_plagiarism_report(g.user_id, paper_id, report)
    except Exception as e:
        # The report is still returned; it just won't be there after a reload.
        logger.warning("Could not save plagiarism report for paper %s: %s", paper_id, e)
        report['notes'].append('This report could not be saved and will not be shown after a reload.')
    logger.info("Paper %s originality: %s", paper_id, report['summary'])
    return jsonify(report), 200


@app.route('/papers/<paper_id>/plagiarism', methods=['GET'])
@require_auth
def latest_plagiarism(paper_id):
    """The newest stored originality report, or 404 if the paper was never checked."""
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        report = db.latest_plagiarism_report(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    except Exception as e:
        logger.warning("Could not read plagiarism report for paper %s: %s", paper_id, e)
        report = None
    if report is None:
        return jsonify({'error': 'NoReport', 'message': 'No originality check has been run yet.'}), 404
    return jsonify(report), 200


# ---------------------------------------------------------------- library

@app.route('/papers', methods=['GET'])
@require_auth
def list_papers():
    return jsonify({'papers': db.list_papers(g.user_id)}), 200


def _paper_detail(user_id, paper_id):
    """Everything the workspace shows; raises db.PaperNotFound."""
    bundle = db.load_paper_bundle(user_id, paper_id)
    paper = db.get_paper_row(user_id, paper_id)
    metadata = db.generation_metadata(user_id, paper_id)
    try:
        report = db.latest_plagiarism_report(user_id, paper_id)
    except Exception as e:
        logger.warning("Could not read plagiarism report for paper %s: %s", paper_id, e)
        report = None
    return {
        'paper': {**bundle['paper'], **paper},
        'authors': bundle['authors'],
        'sections': [{k: s.get(k) for k in ('section_key', 'heading', 'display_order', 'content', 'status')}
                     for s in bundle['sections']],
        'references': bundle['references'],
        'metadata': {k: v for k, v in metadata.items() if k not in ('literature', 'figures', 'latex_source')},
        'figures': _figure_payload((metadata.get('figures') or {}).get('items')),
        'report': report,
    }


@app.route('/papers/<paper_id>', methods=['GET'])
@require_auth
def get_paper(paper_id):
    """Everything the workspace shows: paper, authors, sections, references, latest report, metadata."""
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        return jsonify(_paper_detail(g.user_id, paper_id)), 200
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404


# ---------------------------------------------------------------- LaTeX editor

LATEX_MAX_CHARS = 400_000


def _latex_hash(bundle, figures, mode):
    """Fingerprint of everything a paper's LaTeX source is made from."""
    state = {
        'mode': mode,
        'title': bundle['paper'].get('title'),
        'authors': [{k: a.get(k) for k in ('name', 'email', 'department', 'institution')}
                    for a in bundle['authors'] or []],
        'sections': {s['section_key']: s.get('content') or '' for s in bundle['sections'] or []},
        'references': [{k: r.get(k) for k in ('position', 'raw_citation', 'title', 'authors', 'venue', 'year', 'doi',
                                              'url', 'source')} for r in bundle['references'] or []],
        'figures': [{k: it.get(k) for k in ('id', 'section_key', 'caption', 'table')} for it in figures or []],
    }
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode('utf-8')).hexdigest()


@app.route('/papers/<paper_id>/latex', methods=['GET'])
@require_auth
def get_latex_source(paper_id):
    """
    The paper's LaTeX source for the editor. ?mode=IEEE|SPRINGER (default: the paper's format).
    The source last saved from the editor is returned while the paper is unchanged since (unless ?fresh=1)
    (so the author's own layout, comments and macros stay); otherwise it is generated afresh.
    Returns {latex, mode, source: "saved" | "generated"}.
    """
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        bundle = db.load_paper_bundle(g.user_id, paper_id)
        metadata = db.generation_metadata(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    mode = str(request.args.get('mode') or bundle['paper'].get('formatting_mode') or 'IEEE').upper()
    if mode not in PDF_MODES:
        return jsonify({'error': 'InvalidRequest', 'message': f'mode must be one of {", ".join(PDF_MODES)}'}), 400
    figures = (metadata.get('figures') or {}).get('items') or []
    saved = metadata.get('latex_source') or {}
    fresh = request.args.get('fresh', '').lower() in ('1', 'true', 'yes')
    if not fresh and saved.get('source') and saved.get('mode') == mode and saved.get('hash') == _latex_hash(bundle, figures, mode):
        return jsonify({'latex': saved['source'], 'mode': mode, 'source': 'saved'}), 200
    rendered = formatting.get_template(mode).render(formatting.PaperBundle(**bundle, figures=figures))
    return jsonify({'latex': rendered.latex, 'mode': mode, 'source': 'generated'}), 200


@app.route('/papers/<paper_id>/latex', methods=['PUT'])
@require_auth
def save_latex_source(paper_id):
    """
    Apply an edited LaTeX source to the paper (core/latex_import.py): only the parts
    that differ from what the stored paper renders to are changed.
    Body: {"latex": "...", "mode"?: "IEEE" | "SPRINGER", "dry_run"?: true}
    200 {changed, warnings: [{line, message, severity}], mode, paper}
    422 {error, message, errors, warnings} when the source has errors; nothing is saved.
    """
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    body = request.get_json(silent=True) or {}
    src = body.get('latex')
    if not isinstance(src, str) or not src.strip() or len(src) > LATEX_MAX_CHARS:
        return jsonify({'error': 'InvalidRequest',
                        'message': f'latex must be a non-empty string under {LATEX_MAX_CHARS // 1000}k characters'}), 400
    uid = g.user_id
    try:
        bundle = db.load_paper_bundle(uid, paper_id)
        metadata = db.generation_metadata(uid, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    current = str(bundle['paper'].get('formatting_mode') or 'IEEE').upper()
    mode = str(body.get('mode') or current).upper()
    mode = mode if mode in PDF_MODES else 'IEEE'
    figures_meta = metadata.get('figures') or {}
    try:
        upd = latex_import.import_latex(bundle, figures_meta.get('items') or [], src, mode)
    except latex_import.LatexError as e:
        diags = [d.as_dict() for d in e.diagnostics]
        errors = [d for d in diags if d['severity'] == 'error']
        return jsonify({'error': 'LatexErrors',
                        'message': f'{len(errors)} error{"s" if len(errors) != 1 else ""} in the source; nothing was saved.',
                        'errors': errors, 'warnings': [d for d in diags if d['severity'] != 'error']}), 422
    except Exception:
        logger.exception("Reading the LaTeX source of paper %s failed", paper_id)
        return jsonify({'error': 'ImportFailed', 'message': 'The LaTeX source could not be read.'}), 500

    if body.get('dry_run'):
        return jsonify({'changed': upd['changed'], 'warnings': upd['diagnostics'], 'mode': upd['mode']}), 200
    try:
        if upd['mode'] != current and upd['mode'] in PDF_MODES:
            db.set_formatting_mode(uid, paper_id, upd['mode'])
        if upd['title']:
            db.set_paper_title(uid, paper_id, upd['title'][:500])
        if upd['authors'] is not None:
            db.upsert_paper_authors(uid, paper_id, upd['authors'])
        if upd['references'] is not None:
            db.replace_paper_references(uid, paper_id, upd['references'])
        for key, text in upd['sections'].items():
            db.update_section_content(uid, paper_id, key, text[:60000], status='edited')
        patch = {}
        if upd['figures'] is not None:
            figures_meta = {**figures_meta, 'items': upd['figures']}
            patch['figures'] = figures_meta
        fresh = db.load_paper_bundle(uid, paper_id)
        patch['latex_source'] = {'mode': upd['mode'], 'source': src,
                                 'hash': _latex_hash(fresh, figures_meta.get('items') or [], upd['mode'])}
        db.merge_generation_metadata(uid, paper_id, patch)
        detail = _paper_detail(uid, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    except ValueError as e:
        return jsonify({'error': 'InvalidRequest', 'message': str(e)}), 400
    logger.info("Paper %s: LaTeX edit changed %s", paper_id, ', '.join(upd['changed']) or 'nothing')
    return jsonify({'changed': upd['changed'], 'warnings': upd['diagnostics'], 'mode': upd['mode'],
                    'paper': detail}), 200


PDF_MODES = ('IEEE', 'SPRINGER')


def _figure_payload(items):
    """Figure store items for the client, flowcharts with their SVG drawing."""
    out = []
    for it in items or []:
        item = {k: it.get(k) for k in ('id', 'kind', 'type', 'section_key', 'caption', 'table', 'flowchart', 'source')}
        if it.get('kind') == 'figure' and it.get('flowchart'):
            try:
                item['svg'] = flowchart.svg(flowchart.layout(it['flowchart'], 248))
            except Exception as e:
                logger.warning("Could not draw figure %s: %s", it.get('id'), e)
                item['svg'] = None
        out.append(item)
    return out


@app.route('/papers/<paper_id>', methods=['PATCH'])
@require_auth
def update_paper(paper_id):
    """Change paper settings. Body: {"formatting_mode": "IEEE" | "SPRINGER"}"""
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    body = request.get_json(silent=True) or {}
    mode = str(body.get('formatting_mode') or '').upper()
    if mode not in PDF_MODES:
        return jsonify({'error': 'InvalidRequest',
                        'message': f'formatting_mode must be one of {", ".join(PDF_MODES)}'}), 400
    try:
        db.set_formatting_mode(g.user_id, paper_id, mode)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    return jsonify({'paper_id': paper_id, 'formatting_mode': mode}), 200


@app.route('/papers/<paper_id>/pdf', methods=['GET'])
@require_auth
def paper_pdf(paper_id):
    """
    The paper typeset as a print-ready PDF (core/typeset): IEEE conference or
    Springer LNCS. ?mode= overrides the paper's formatting_mode; ?download=1
    sends it as an attachment. The X-Typeset-Report header carries page count,
    float placement and warnings as JSON.
    """
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        bundle = db.load_paper_bundle(g.user_id, paper_id)
        metadata = db.generation_metadata(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    mode = str(request.args.get('mode') or bundle['paper'].get('formatting_mode') or 'IEEE').upper()
    if mode not in PDF_MODES:
        return jsonify({'error': 'FormatNotSupported', 'message': f'{mode} is not available as PDF',
                        'supported': list(PDF_MODES)}), 501
    if not any((s.get('content') or '').strip() for s in bundle['sections']):
        return jsonify({'error': 'NotReady', 'message': 'The paper has no text yet'}), 409
    try:
        pdf, report = render_pdf(bundle, metadata.get('figures') or {}, mode)
    except Exception as e:
        logger.exception("Typesetting paper %s as %s failed", paper_id, mode)
        return jsonify({'error': 'TypesetError', 'message': str(e)}), 500
    title = (bundle['paper'].get('title') or 'paper').strip()
    safe = re.sub(r'[^A-Za-z0-9]+', '_', title).strip('_')[:60] or 'paper'
    disposition = 'attachment' if request.args.get('download') in ('1', 'true') else 'inline'
    resp = Response(pdf, mimetype='application/pdf')
    resp.headers['Content-Disposition'] = f'{disposition}; filename="{safe}_{mode}.pdf"'
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Typeset-Report'] = json.dumps({k: report[k] for k in ('pages', 'warnings')})
    resp.headers['Access-Control-Expose-Headers'] = 'X-Typeset-Report, Content-Disposition'
    return resp


@app.route('/papers/<paper_id>', methods=['DELETE'])
@require_auth
def delete_paper(paper_id):
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        db.delete_paper(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    return jsonify({'deleted': paper_id}), 200


@app.route('/papers/<paper_id>/sections/<section_key>', methods=['PUT'])
@require_auth
def update_section(paper_id, section_key):
    """Save the user's edit of one section. Body: {"content": "..."}"""
    if not _valid_paper_id(paper_id) or section_key not in SECTIONS_BY_KEY:
        return jsonify({'error': 'NotFound', 'message': 'Section not found'}), 404
    body = request.get_json(silent=True) or {}
    content = body.get('content')
    if not isinstance(content, str) or len(content) > 60000:
        return jsonify({'error': 'InvalidRequest', 'message': 'content must be a string under 60k characters'}), 400
    try:
        db.update_section_content(g.user_id, paper_id, section_key, content, status='edited')
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    return jsonify({'section_key': section_key, 'content': content, 'status': 'edited'}), 200


@app.route('/papers/<paper_id>/deplagiarize', methods=['POST'])
@require_auth
def deplagiarize_paper(paper_id):
    """
    Run Model II on the saved paper: detect -> rewrite -> verify -> re-check.
    Server-Sent Events by default:
      event: originality -> {phase, ...}   (detecting, detected, planned, rewrote, verifying, verified)
      event: done        -> {originality, deplagiarization, report, sections}
      event: error       -> {error, message}
    ?stream=false returns the done payload as JSON.
    """
    if not _valid_paper_id(paper_id):
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404
    try:
        bundle = db.load_paper_bundle(g.user_id, paper_id)
        metadata = db.generation_metadata(g.user_id, paper_id)
    except db.PaperNotFound:
        return jsonify({'error': 'NotFound', 'message': 'Paper not found'}), 404

    sections = [{'section_key': s['section_key'], 'heading': s['heading'], 'content': s['content']}
                for s in bundle['sections']
                if (s.get('content') or '').strip() and s['section_key'] not in plagiarism.SKIP_SECTIONS]
    if not sections:
        return jsonify({'error': 'NothingToCheck', 'message': 'This paper has no generated text yet.'}), 400

    user_id = g.user_id
    events = queue.Queue()

    def work():
        try:
            out = run_originality_pass(
                rag_pipeline, user_id, paper_id, sections, bundle['references'],
                metadata.get('literature') or [],
                emit=lambda phase, data: events.put(('originality', {'phase': phase, **data})),
                deplagiarize=True,
            )
            events.put(('done', out))
        except Exception as e:
            logger.exception("De-plagiarization of paper %s failed", paper_id)
            events.put(('error', {'error': 'DeplagiarizeFailed', 'message': str(e)}))

    threading.Thread(target=work, name=f'deplag-{paper_id[:8]}', daemon=True).start()

    if request.args.get('stream', 'true').lower() in ('false', '0', 'no'):
        while True:
            name, data = events.get()
            if name == 'done':
                return jsonify(data), 200
            if name == 'error':
                return jsonify(data), 500

    def stream():
        while True:
            try:
                name, data = events.get(timeout=15)
            except queue.Empty:
                yield ': keepalive\n\n'
                continue
            yield f'event: {name}\ndata: {json.dumps(data)}\n\n'
            if name in ('done', 'error'):
                return

    return Response(stream(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


CONFERENCE_CACHE_TTL = timedelta(hours=24)
CONFERENCE_MIN_REFRESH = timedelta(minutes=10)     # floor for a forced refresh


@app.route('/conferences', methods=['POST'])
@require_auth
def get_conferences():
    """
    Cache refresh + read for the conference finder. Requires a Supabase token.
    Body: {"domain": "computer vision", "refresh": false}

    The frontend reads public.conferences directly from Supabase; it calls this
    only when a topic has no rows or they are stale. Real sources only
    (core/conference_scraper.py); if none can be reached the answer is an empty
    list with status "unavailable" and the per-source reasons.
    """
    body = request.get_json(silent=True) or {}
    domain = str(body.get('domain') or '').strip()
    query = conference_scraper.normalize_query(domain)
    if not query:
        return jsonify({'status': 'error', 'message': 'Missing domain'}), 400

    now = datetime.now(timezone.utc)
    last = db.conferences_fetched_at(query)
    age = now - last if last else None
    stale = age is None or age > CONFERENCE_CACHE_TTL
    forced = bool(body.get('refresh')) and (age is None or age > CONFERENCE_MIN_REFRESH)
    if not (stale or forced):
        rows = db.list_conferences(query, now.date())
        return jsonify({'status': 'cached', 'refreshed': False, 'fetched_at': last.isoformat(),
                        'count': len(rows), 'data': rows}), 200

    started = time.monotonic()
    try:
        result = conference_scraper.find_conferences(domain, today=now.date(), relevance=rag_pipeline.relevance)
    except Exception as e:
        logger.exception("Conference refresh for %r failed", query)
        db.log_generation_event(g.user_id, None, 'conference_search', None, None, None,
                                None, None, _elapsed_ms(started), False, str(e))
        return jsonify({'status': 'error', 'message': 'Conference refresh failed', 'data': []}), 500

    db.log_generation_event(g.user_id, None, 'conference_search', None, None, None,
                            None, None, _elapsed_ms(started), result.status != 'unavailable',
                            None if result.status != 'unavailable' else 'all conference sources failed')

    if result.status == 'unavailable':
        return jsonify({
            'status': 'unavailable',
            'message': 'No conference source could be reached. Nothing is shown rather than guessed.',
            'sources': result.sources, 'count': 0, 'data': [],
        }), 503

    rows_out = [conference_scraper.to_row(v, domain, query) for v in result.venues]
    db.upsert_conferences(rows_out)
    db.untag_conferences(query, {r['external_id'] for r in rows_out})
    rows = db.list_conferences(query, now.date())
    return jsonify({
        'status': result.status, 'refreshed': True, 'sources': result.sources,
        'dropped': {'expired': result.dropped_expired, 'journals': result.dropped_journals,
                    'off_topic': result.dropped_off_topic},
        'count': len(rows), 'data': rows,
    }), 200


if __name__ == '__main__':
    app.run(
        host=settings.FLASK_HOST,
        port=settings.FLASK_PORT,
        debug=(settings.FLASK_ENV == 'development')
    )
