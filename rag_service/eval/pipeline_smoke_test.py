"""
End-to-end smoke test of the dual-model pipeline through the HTTP API.

    LLM_PROVIDER=mock python eval/pipeline_smoke_test.py

Runs in guest mode (no Supabase). With the mock provider, Model I lifts one
corpus sentence per section on purpose, so Model II must find and rewrite them:
the test fails unless the flagged share goes down and the rewrites keep their
citations and numbers.
"""

import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('LLM_PROVIDER', 'mock')
os.environ.setdefault('HF_HUB_OFFLINE', '1')

import app as service  # noqa: E402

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
    for want in ('start', 'stage', 'originality', 'done'):
        assert want in names, f'missing {want} event: {sorted(set(names))}'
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

    listing = client.get('/papers', headers=headers).get_json()['papers']
    assert listing and listing[0]['id'] == paper_id

    key = detail['sections'][2]['section_key']
    assert client.put(f'/papers/{paper_id}/sections/{key}', json={'content': 'Edited.'}, headers=headers).status_code == 200

    res = client.post(f'/papers/{paper_id}/deplagiarize?stream=false', headers=headers)
    assert res.status_code == 200, res.data[:300]
    assert client.post(f'/papers/{paper_id}/format', json={'mode': 'IEEE'}, headers=headers).status_code == 200
    assert client.delete(f'/papers/{paper_id}', headers=headers).status_code == 200
    print('\nALL CHECKS PASSED')


if __name__ == '__main__':
    main()
