"""
The originality pass shared by /generate (stage 2 of the pipeline) and
/papers/<id>/deplagiarize: run Model II over a paper and persist the outcome.

  check only      -> report saved, generation_metadata.originality updated
  de-plagiarize   -> rewritten sections saved (status 'edited'), the final
                     report saved, generation_metadata.originality and
                     .deplagiarization updated
"""

import logging
import time

from core import db, plagiarism
from core.deplagiarizer import Deplagiarizer, changes_log, originality_summary

logger = logging.getLogger(__name__)


def _elapsed_ms(start):
    return int((time.monotonic() - start) * 1000)


def run_originality_pass(pipeline, user_id, paper_id, sections, references=(), literature=(),
                         emit=None, deplagiarize=True):
    """
    sections: [{section_key, heading, content}]. Returns
    {'report', 'originality', 'deplagiarization' (or None), 'sections' (key -> text)}.
    Raises on checker failure; the caller decides whether that aborts anything.
    """
    emit = emit or (lambda *_: None)
    started = time.monotonic()
    checker = plagiarism.get_checker(pipeline)

    if not deplagiarize:
        emit('detecting', {})
        report = checker.check(sections, references, literature,
                               progress=lambda done, total, heading: emit('detecting', {
                                   'round': 0, 'done': done, 'total': total, 'heading': heading}))
        summary = originality_summary(report=report)
        _save(user_id, paper_id, report, {'originality': summary})
        db.log_generation_event(user_id, paper_id, 'plagiarism_check', None, None, None,
                                None, None, _elapsed_ms(started), True, None)
        return {'report': report, 'originality': summary, 'deplagiarization': None,
                'sections': {s['section_key']: s['content'] for s in sections}}

    emit('detecting', {})
    dep = Deplagiarizer(checker)
    result = dep.run(sections, references, literature, emit=emit)

    for key in result['changed_sections']:
        try:
            db.update_section_content(user_id, paper_id, key, result['sections'][key], status='edited')
        except Exception:
            logger.exception("Could not save rewritten section %s of paper %s", key, paper_id)

    summary = originality_summary(result)
    log = _carry_forward(user_id, paper_id, changes_log(result), summary, result['sections'])
    _save(user_id, paper_id, result['report'], {'originality': summary, 'deplagiarization': log})
    db.log_generation_event(user_id, paper_id, 'plagiarism_check', None, result['model']['model'],
                            result['model']['provider'], result['tokens']['prompt'] or None,
                            result['tokens']['completion'] or None, _elapsed_ms(started), True, None)
    logger.info("Paper %s originality: flagged %.1f%% -> %.1f%% (%d rewritten, %d unresolved, %d round(s))",
                paper_id, result['before']['flagged'], result['after']['flagged'],
                result['rewritten'], result['unresolved'], result['rounds'])
    return {'report': result['report'], 'originality': summary, 'deplagiarization': log,
            'sections': result['sections']}


def _carry_forward(user_id, paper_id, log, summary, sections):
    """
    Keep what earlier Model II runs on this paper did: their rewrites that are
    still in the text stay in the change log (so the workspace can keep
    highlighting them), and "before" stays the paper's first measurement.
    Mutates and returns log; summary's *_before fields follow log['before'].
    """
    try:
        prev = (db.generation_metadata(user_id, paper_id) or {}).get('deplagiarization')
    except Exception:
        prev = None
    if not prev:
        return log
    redone = {(c['section_key'], c['original']) for c in log['changes']}
    kept = [c for c in prev.get('changes', [])
            if c.get('status') == 'rewritten' and c.get('rewritten')
            and c['rewritten'] in (sections.get(c['section_key']) or '')
            and (c['section_key'], c['original']) not in redone]
    if kept:
        log['changes'] = kept + log['changes']
        log['rewritten'] += len(kept)
        log['changed_sections'] = sorted(set(log['changed_sections']) | {c['section_key'] for c in kept})
    if prev.get('before'):
        log['before'] = prev['before']
        summary['similarity_before'] = prev['before'].get('similarity', summary['similarity_before'])
        summary['flagged_before'] = prev['before'].get('flagged', summary['flagged_before'])
    summary['rewritten'] = log['rewritten']
    return log


def _save(user_id, paper_id, report, metadata_patch):
    try:
        db.insert_plagiarism_report(user_id, paper_id, report)
    except Exception as e:
        logger.warning("Could not save plagiarism report for paper %s: %s", paper_id, e)
        report.setdefault('notes', []).append('This report could not be saved and will not be shown after a reload.')
    try:
        db.merge_generation_metadata(user_id, paper_id, metadata_patch)
    except Exception:
        logger.exception("Could not save originality metadata for paper %s", paper_id)
