"""
Model III reply parsing: the JSON slips small models make must not cost the
paper its figures and tables.

    python eval/figures_test.py

No network. Covers the slips seen from Llama 3.1 8B on FastRouter (`"label ""`
for `"label": ""`), the other punctuation it drops, cut-off replies, and valid
JSON that must come through unchanged.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.figures.planner import parse_json, validate_plan  # noqa: E402

CASES = [
    ('valid JSON unchanged', '{"a": [true, false, null, -1.5e3], "b": {}, "c": "x: y, z"}',
     {'a': [True, False, None, -1500.0], 'b': {}, 'c': 'x: y, z'}),
    ('key slip: closing quote and colon dropped (live Llama 3.1 8B)',
     '{"edges": [{"from": "n1", "to": "n2", "label": ""}, {"from": "n2", "to": "n3", "label ""}]}',
     {'edges': [{'from': 'n1', 'to': 'n2', 'label': ''}, {'from': 'n2', 'to': 'n3', 'label': ''}]}),
    ('key slip with a value', '{"edges": [{"from": "n1", "to": "n2", "label "Yes"}]}',
     {'edges': [{'from': 'n1', 'to': 'n2', 'label': 'Yes'}]}),
    ('key with a stray quote and no value (live Llama 3.1 8B)',
     '{"edges": [{"from": "n1", "to": "n2", "label "}, {"from": "n1", "to": "n3", "label "}]}',
     {'edges': [{'from': 'n1', 'to': 'n2', 'label ': None}, {'from': 'n1', 'to': 'n3', 'label ': None}]}),
    ('missing colon', '{"a": 1, "label" "", "b": [1, 2]}', {'a': 1, 'label': '', 'b': [1, 2]}),
    ('missing comma between members', '{"a": 1 "b": 2}', {'a': 1, 'b': 2}),
    ('missing comma between array items', '{"r": [["x" "y"] ["z", "w"]]}', {'r': [['x', 'y'], ['z', 'w']]}),
    ('trailing commas', '{"a": [1, 2,], "b": {"c": 3,},}', {'a': [1, 2], 'b': {'c': 3}}),
    ('doubled comma', '{"a": 1,, "b": 2}', {'a': 1, 'b': 2}),
    ('punctuation inside strings untouched', '{"t": "a: b, c } ] {", "u" "x"}', {'t': 'a: b, c } ] {', 'u': 'x'}),
    ('escaped quotes inside strings', '{"t": "say \\"hi\\"" "u": 1}', {'t': 'say "hi"', 'u': 1}),
    ('a value with a trailing space is not a key slip', '{"rows": [["Yes ", "No"]]}', {'rows': [['Yes ', 'No']]}),
    ('fences and prose around the object', 'Here is the plan:\n```json\n{"a" 1}\n```\nDone.', {'a': 1}),
    ('cut off inside an array', '{"figures": [{"id": "n1", "rows": [["a", "b"], ["c"',
     {'figures': [{'id': 'n1', 'rows': [['a', 'b'], ['c']]}]}),
    ('cut off inside a string', '{"caption": "Workflow of the prop', {'caption': 'Workflow of the prop'}),
    ('cut off after a key', '{"a": 1, "b"', {'a': 1, 'b': None}),
]

QUESTIONNAIRE = {
    'research_topic': 'Detecting fake news with a hybrid CNN-LSTM model',
    'system_workflow': 'Data collection -> Preprocessing -> GloVe embedding -> CNN -> BiLSTM -> Softmax',
    'comparison_baselines': 'Logistic regression, SVM, standalone LSTM',
    'quantitative_results': 'Accuracy 94.2% on ISOT; logistic regression 86.1%, SVM 88.4%, LSTM 91.0%.',
}

# A whole plan written with the live model's slip on every unlabeled edge.
LIVE_SHAPED = '''

{
  "figures": [
    {
      "section": "methodology",
      "caption": "End-to-end pipeline of the proposed method",
      "nodes": [
        {"id": "n1", "label": "Data collection", "detail": "", "shape": "terminal"},
        {"id": "n2", "label": "Text preprocessing", "detail": "", "shape": "process"},
        {"id": "n3", "label": "GloVe embedding", "detail": "", "shape": "process"},
        {"id": "n4", "label": "Softmax classification", "detail": "", "shape": "terminal"}
      ],
      "edges": [
        {"from": "n1", "to": "n2", "label": ""},
        {"from": "n2", "to": "n3", "label ""},
        {"from": "n3", "to": "n4", "label ""}
      ]
    }
  ],
  "tables": [
    {
      "section": "results_and_discussion",
      "caption": "Accuracy of the proposed method and the baselines",
      "columns": ["Method", "Accuracy"],
      "rows": [["Hybrid CNN-LSTM", "94.2%"], ["Logistic regression", "86.1%"], ["SVM", "88.4%"], ["Standalone LSTM", "91.0%"]]
    }
  ]
}'''


def flowchart_cases():
    """Validation of flowchart shapes the live model produced."""
    from core.figures.planner import validate_flowchart
    out = []
    # Edges filed among the nodes (live Llama 3.1 8B) and a decision with unlabeled exits.
    raw = {'section': 'experimental_setup', 'caption': 'Training and evaluation procedure',
           'nodes': [{'id': 'n1', 'label': 'Data', 'shape': 'data'},
                     {'id': 'n2', 'label': 'Split', 'shape': 'decision'},
                     {'from': 'n2', 'to': 'n1', 'label': 'Yes'}, {'from': 'n2', 'to': 'n3', 'label': 'No'},
                     {'id': 'n3', 'label': 'Train', 'shape': 'process'},
                     {'id': 'n4', 'label': 'Evaluate', 'shape': 'process'},
                     {'id': 'n5', 'label': 'Test', 'shape': 'terminal'}],
           'edges': [{'from': 'n1', 'to': 'n2'}, {'from': 'n2', 'to': 'n3'}, {'from': 'n2', 'to': 'n4'},
                     {'from': 'n3', 'to': 'n5'}]}
    fc = validate_flowchart(raw, 1)['flowchart']
    labels = [n['label'] for n in fc['nodes']]
    out.append(('edges among the nodes are not drawn as nodes', 'Yes' not in labels and 'No' not in labels
                and labels == ['Data', 'Split', 'Train', 'Evaluate', 'Test']))
    out.append(('edge ids still resolve after the misfiled entries',
                [(e['from'], e['to']) for e in fc['edges']] == [('n1', 'n2'), ('n2', 'n3'), ('n2', 'n4'), ('n3', 'n5')]))
    out.append(('a decision with unlabeled exits is drawn as a step',
                next(n for n in fc['nodes'] if n['label'] == 'Split')['shape'] == 'process'))
    # A labelled yes/no check stays a decision.
    raw = {'nodes': [{'id': 'a', 'label': 'Model training'}, {'id': 'b', 'label': 'Validation check', 'shape': 'decision'},
                     {'id': 'c', 'label': 'Test-set evaluation'}, {'id': 'd', 'label': 'Tune hyperparameters'}],
           'edges': [{'from': 'a', 'to': 'b'}, {'from': 'b', 'to': 'c', 'label': 'Yes'},
                     {'from': 'b', 'to': 'd', 'label': 'No'}, {'from': 'd', 'to': 'a'}]}
    fc = validate_flowchart(raw, 2)['flowchart']
    out.append(('a labelled yes/no check stays a decision',
                next(n for n in fc['nodes'] if n['label'] == 'Validation check')['shape'] == 'decision'))
    # Live reply: "Data Split" as a diamond with Yes/No exits. Not a question: drawn as a step, no labels.
    raw = {'nodes': [{'id': 'n1', 'label': 'Data Split', 'shape': 'decision', 'detail': '70/10/20 split'},
                     {'id': 'n2', 'label': 'Training'}, {'id': 'n3', 'label': 'Validation'},
                     {'id': 'n4', 'label': 'Testing'}, {'id': 'n5', 'label': 'Model Evaluation'}],
           'edges': [{'from': 'n1', 'to': 'n2', 'label': 'Yes'}, {'from': 'n1', 'to': 'n3', 'label': 'No'},
                     {'from': 'n2', 'to': 'n3'}, {'from': 'n3', 'to': 'n4'}, {'from': 'n4', 'to': 'n5'}]}
    fc = validate_flowchart(raw, 4)['flowchart']
    out.append(('a diamond that asks nothing ("Data Split") is drawn as a step without Yes/No',
                fc['nodes'][0]['shape'] == 'process' and not any(e['label'] for e in fc['edges'])))
    from core.figures.planner import is_question
    asks = ['Loss converged?', 'Is the data balanced', 'Accuracy >= 90%', 'Validation check', 'Stopping criterion met']
    plain = ['Data Split', 'Training', 'Feature Extraction', 'Model Evaluation']
    out.append(('questions and conditions are recognised, plain steps are not',
                all(is_question(x) for x in asks) and not any(is_question(x) for x in plain)))
    # Two unjoined chains: only the larger is drawn.
    raw = {'nodes': [{'id': f'n{i}', 'label': f'Step number {i}'} for i in range(1, 7)],
           'edges': [{'from': 'n1', 'to': 'n2'}, {'from': 'n2', 'to': 'n3'}, {'from': 'n3', 'to': 'n4'},
                     {'from': 'n5', 'to': 'n6'}]}
    fc = validate_flowchart(raw, 3)['flowchart']
    out.append(('a second, unjoined chain is dropped', [n['label'] for n in fc['nodes']] ==
                ['Step number 1', 'Step number 2', 'Step number 3', 'Step number 4'] and len(fc['edges']) == 3))
    return out


def main():
    failures = 0
    for name, ok in flowchart_cases():
        failures += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    for name, raw, want in CASES:
        got = parse_json(raw)
        ok = got == want
        failures += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ('' if ok else f'\n       got {json.dumps(got)}'))
    data = parse_json(LIVE_SHAPED)
    assert data is not None, 'the live-shaped plan must parse'
    source = json.dumps(QUESTIONNAIRE)
    figures, tables = validate_plan(data, QUESTIONNAIRE, source)
    ok = len(figures) == 1 and len(tables) == 1 and len(figures[0]['flowchart']['edges']) == 3 \
        and len(tables[0]['table']['rows']) == 4
    failures += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} live-shaped plan keeps its flowchart (3 edges) and its table (4 rows)")
    if failures:
        print(f'\n{failures} FAILED')
        sys.exit(1)
    print(f'\nALL {len(CASES) + 1 + len(flowchart_cases())} FIGURE PARSING AND VALIDATION CASES PASSED')


if __name__ == '__main__':
    main()
