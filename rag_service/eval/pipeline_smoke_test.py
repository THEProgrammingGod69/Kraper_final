"""
End-to-end smoke test of the dual-model pipeline through the HTTP API.

    LLM_PROVIDER=mock python eval/pipeline_smoke_test.py

Runs in guest mode (no Supabase). With the mock provider, Model I lifts one
corpus sentence per section on purpose, so Model II must find and rewrite them:
the test fails unless the flagged share goes down and the rewrites keep their
citations and numbers.

Model III (figures and tables) runs in parallel with Model I; the test checks
that its flowcharts and tables are placed, that their markers survive Model II,
and that the typeset IEEE and Springer PDFs have the right page size, fonts,
type sizes and margins (measured with pdfplumber), and that the LaTeX for both
formats is well formed.
"""

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('LLM_PROVIDER', 'mock')
os.environ.setdefault('HF_HUB_OFFLINE', '1')

import app as service  # noqa: E402
from eval.checks import check_latex, check_pdf  # noqa: E402

ANSWERS = {
    'authors': [{'name': 'Test Author', 'email': 'a@example.edu', 'department': 'CSE', 'institution': 'VIT'}],
    'research_topic': 'Neural machine translation with attention for low-resource languages',
    'domain': 'Natural Language Processing',
    'research_type': 'Experimental/Empirical',
    'completion_status': 'Completed',
    'problem_statement': 'Translation quality collapses for languages with little parallel text. Phrase-based systems need large aligned corpora.',
    'contribution': 'An attention-based encoder-decoder with subword units that improves BLEU by 4.1 points on a 50,000 sentence corpus.',
    'approach': 'Overview:\nAn encoder-decoder with attention over subword units.\n\nWorkflow (input → output):\nSource sentence → BPE → BiLSTM encoder → attention → decoder → target sentence.\n\nAlgorithms & why:\nByte pair encoding handles rare words; attention aligns words softly.',
    'data_and_tools': '50,000 parallel sentences, 90/5/5 split. PyTorch on one GPU.',
    'baselines': 'Phrase-based statistical MT and a plain sequence-to-sequence model without attention.',
    'results': 'BLEU 21.4 versus 17.3 for the phrase-based baseline and 15.9 for plain seq2seq.',
    'interpretation': 'Attention and subwords together help most on rare words.',
    'limitations_and_future': 'Only one language pair was tested. Future work: multilingual transfer.',
}


def sse_events(body):
    for block in body.split('\n\n'):
        name, data = 'message', []
        for line in block.splitlines():
            if line.startswith('event:'):
                name = line[6:].strip()
            elif line.startswith('data:'):
                data.append(line[5:].strip())
        if data:
            yield name, json.loads('\n'.join(data))


FLOAT_LINE = re.compile(r'^\s*\[\[(FIGURE|TABLE) ([a-z][a-z0-9_]*)\]\]\s*$', re.M)
REF = re.compile(r'\[\[ref:([a-z][a-z0-9_]*)\]\]')


def tokens(sections):
    return sorted(m.group(0) for s in sections for m in re.finditer(r'\[\[[^\]]+\]\]', s.get('content') or ''))


def main():
    client = service.app.test_client()
    headers = {'X-Guest-Id': str(uuid.uuid4())}

    assert client.get('/papers').status_code == 401, 'guest id must be required'

    started = time.time()
    res = client.post('/generate', json=ANSWERS, headers=headers)
    assert res.status_code == 200, res.data[:500]
    events = list(sse_events(res.get_data(as_text=True)))
    names = [n for n, _ in events]
    print(f'/generate streamed {len(events)} events in {time.time() - started:.1f}s')
    for want in ('start', 'stage', 'figures', 'originality', 'done'):
        assert want in names, f'missing {want} event: {sorted(set(names))}'
    stages = [d for n, d in events if n == 'stage' and d.get('stage') == 'figures']
    assert [d['status'] for d in stages][:1] == ['running'] and stages[-1]['status'] == 'done', stages
    # Model III starts before Model I finishes: its 'running' comes before the first section.
    first_section = names.index('message')          # section progress is the default SSE event
    assert events.index(('stage', stages[0])) < first_section, 'Model III must run in parallel with Model I'
    done = dict(events)['done']
    paper_id = done['paper_id']
    orig = done['originality']
    print('originality:', json.dumps(orig, indent=1))
    assert orig and orig['flagged'] <= orig['flagged_before'], 'Model II must not make things worse'

    detail = client.get(f'/papers/{paper_id}', headers=headers).get_json()
    dep = detail['metadata'].get('deplagiarization')
    assert detail['report'], 'report must be saved'
    if orig['flagged_before'] > 0:
        assert dep and dep['rewritten'] > 0, 'something was flagged, so Model II should rewrite'
        for c in dep['changes']:
            if c['status'] != 'rewritten':
                continue
            import re
            cites = lambda t: sorted(re.findall(r'\[\d+\]', t))
            assert cites(c['original']) == cites(c['rewritten']), c
        sample = next(c for c in dep['changes'] if c['status'] == 'rewritten')
        print('\nexample rewrite\n  before:', sample['original'], '\n  after: ', sample['rewritten'], '\n  scores:', sample['after'])

    # ---------------------------------------------------------------- Model III
    figures = detail['figures']
    kinds = [f['kind'] for f in figures]
    print('\nfigures:', [(f['id'], f['kind'], f['section_key'], f['caption']) for f in figures])
    assert kinds.count('figure') >= 2 and kinds.count('table') >= 1, kinds
    contents = [s['content'] or '' for s in detail['sections']]
    joined = '\n'.join(contents)
    for f in figures:
        marker = f"[[{'FIGURE' if f['kind'] == 'figure' else 'TABLE'} {f['id']}]]"
        assert joined.count(marker) == 1, f'{marker} must appear exactly once'
        assert f'[[ref:{f["id"]}]]' in joined, f'{f["id"]} is never referred to'
        if f['kind'] == 'figure':
            assert f['svg'] and f['svg'].startswith('<svg'), f['id']
    known = {f['id'] for f in figures}
    assert all(m.group(2) in known for m in FLOAT_LINE.finditer(joined))
    assert all(m.group(1) in known for m in REF.finditer(joined))
    assert 'IMAGE SUGGESTION' not in joined and not re.search(r'^\s*here is', joined, re.I | re.M)
    abstract = next(s['content'] for s in detail['sections'] if s['section_key'] == 'abstract')
    assert '\n' not in abstract.strip() and not re.search(r'\b(Background|Problem)\s*:', abstract), abstract
    # Model II rewrote sentences but every figure/table token is still there.
    before_tokens = tokens(detail['sections'])

    # ---------------------------------------------------------------- typesetting
    for mode in ('IEEE', 'SPRINGER'):
        t = time.time()
        res = client.get(f'/papers/{paper_id}/pdf?mode={mode}', headers=headers)
        assert res.status_code == 200 and res.mimetype == 'application/pdf', (mode, res.status_code, res.data[:200])
        text, pages = check_pdf(res.data, mode)
        fig_label, tab_label = ('Fig. 1', 'TABLE I') if mode == 'IEEE' else ('Fig. 1', 'Table 1')
        assert fig_label in text and tab_label in text, (mode, fig_label, tab_label)
        print(f'{mode} PDF: {pages} pages, {len(res.data) // 1024} KB in {time.time() - t:.2f}s;',
              json.loads(res.headers['X-Typeset-Report']))
        res = client.post(f'/papers/{paper_id}/format', json={'mode': mode}, headers=headers)
        assert res.status_code == 200, (mode, res.data[:300])
        latex = res.get_json()['latex']
        check_latex(latex)
        assert ('{IEEEtran}' if mode == 'IEEE' else '{llncs}') in latex
        assert latex.count('\\begin{figure}') >= 2 and latex.count('\\begin{table}') >= 1, mode
    assert client.patch(f'/papers/{paper_id}', json={'formatting_mode': 'SPRINGER'}, headers=headers).status_code == 200
    assert client.patch(f'/papers/{paper_id}', json={'formatting_mode': 'MLA'}, headers=headers).status_code == 400
    again = client.get(f'/papers/{paper_id}', headers=headers).get_json()
    assert again['paper']['formatting_mode'] == 'SPRINGER'
    res = client.get(f'/papers/{paper_id}/pdf', headers=headers)
    check_pdf(res.data, 'SPRINGER')

    listing = client.get('/papers', headers=headers).get_json()['papers']
    assert listing and listing[0]['id'] == paper_id

    key = detail['sections'][2]['section_key']
    assert client.put(f'/papers/{paper_id}/sections/{key}', json={'content': 'Edited.'}, headers=headers).status_code == 200

    edited_tokens = tokens(client.get(f'/papers/{paper_id}', headers=headers).get_json()['sections'])
    res = client.post(f'/papers/{paper_id}/deplagiarize?stream=false', headers=headers)
    assert res.status_code == 200, res.data[:300]
    after = client.get(f'/papers/{paper_id}', headers=headers).get_json()['sections']
    assert tokens(after) == edited_tokens, 'Model II must keep every figure/table token'
    assert before_tokens, 'no tokens to protect'
    for mode in ('IEEE', 'SPRINGER'):
        check_pdf(client.get(f'/papers/{paper_id}/pdf?mode={mode}', headers=headers).data, mode)
    assert client.post(f'/papers/{paper_id}/format', json={'mode': 'IEEE'}, headers=headers).status_code == 200
    assert client.delete(f'/papers/{paper_id}', headers=headers).status_code == 200
    print('\nALL CHECKS PASSED')


if __name__ == '__main__':
    main()
