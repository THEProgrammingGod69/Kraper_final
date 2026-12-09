"""
Checks shared by the typesetting tests: a typeset PDF has the page size,
fonts, type sizes and margins of its format, and generated LaTeX is well
formed. Measured with pdfplumber on the real output.
"""

import io
import re

# Geometry and type of the typeset formats (core/typeset/document.py).
PDF_SPECS = {
    'IEEE': dict(page=(612.0, 792.0), x=(49.0, 571.0), body=9.963, title=23.91, caption=7.97),
    'SPRINGER': dict(page=(595.28, 841.89), x=(124.72, 470.56), body=9.963, title=14.35, caption=8.966),
}


def check_pdf(data, mode, captions=True):
    """Returns (text, pages). Raises AssertionError on the first problem."""
    import pdfplumber
    spec = PDF_SPECS[mode]
    assert data[:5] == b'%PDF-', 'not a PDF'
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        assert pdf.pages, 'empty PDF'
        sizes, fonts, text, times_sizes = {}, {}, [], {}
        for page in pdf.pages:
            assert abs(page.width - spec['page'][0]) < 0.5 and abs(page.height - spec['page'][1]) < 0.5, \
                (mode, page.width, page.height)
            for c in page.chars:
                if not c['fontname'].startswith(('Times', 'Courier', 'Symbol')):
                    continue        # flowchart labels (Helvetica) live inside the figure box
                sizes[round(c['size'], 2)] = sizes.get(round(c['size'], 2), 0) + 1
                if c['fontname'].startswith('Times'):
                    times_sizes[round(c['size'], 2)] = times_sizes.get(round(c['size'], 2), 0) + 1
                fonts[c['fontname']] = fonts.get(c['fontname'], 0) + 1
                # Everything stays inside the text block (running heads and page numbers included).
                assert spec['x'][0] - 1.5 <= c['x0'] and c['x1'] <= spec['x'][1] + 1.5, \
                    (mode, page.page_number, c['text'], round(c['x0'], 1), round(c['x1'], 1))
            for c in page.chars:     # and nothing at all leaves the page
                assert 0 <= c['x0'] and c['x1'] <= page.width and 0 <= c['top'] and c['bottom'] <= page.height, \
                    (mode, page.page_number, c['text'])
            text.append(page.extract_text() or '')
        full = '\n'.join(text).replace('\xa0', ' ')      # no-break spaces read as spaces
        pages = len(pdf.pages)
    # Body text is set at the format's size and carries a large share of the text
    # (a short paper with a long reference list can have more 9 pt than 10 pt text).
    body_chars = sum(n for sz, n in sizes.items() if abs(sz - spec['body']) < 0.05)
    assert body_chars >= 0.3 * sum(sizes.values()), (mode, 'body size', max(sizes, key=sizes.get))
    assert max(fonts, key=fonts.get) == 'Times-Roman', (mode, fonts)
    # The largest Times text is the title (display-math operators in Symbol may be bigger, as in TeX).
    title = max(sz for sz, n in times_sizes.items())
    assert abs(title - spec['title']) < 0.05, (mode, 'title size', title)
    if captions:
        assert round(spec['caption'], 2) in sizes, (mode, 'caption size missing', sorted(sizes))
    for bad in ('\ufffd', '[[', ']]', 'IMAGE SUGGESTION', '\x00'):
        assert bad not in full, (mode, f'{bad!r} in the PDF text')
    return full, pages


def check_latex(latex):
    body = re.sub(r'\\[{}%$&#_]', '', latex)
    depth = 0
    for ch in body:
        depth += {'{': 1, '}': -1}.get(ch, 0)
        assert depth >= 0, 'unbalanced braces'
    assert depth == 0, 'unbalanced braces'
    stack = []
    for m in re.finditer(r'\\(begin|end)\{(\w+\*?)\}', latex):
        if m.group(1) == 'begin':
            stack.append(m.group(2))
        else:
            assert stack and stack.pop() == m.group(2), f'mismatched \\end{{{m.group(2)}}}'
    assert not stack, stack
    labels = set(re.findall(r'\\label\{([^}]+)\}', latex))
    assert set(re.findall(r'\\ref\{([^}]+)\}', latex)) <= labels, 'dangling \\ref'
    cites = {k for g in re.findall(r'\\cite\{([^}]+)\}', latex) for k in g.split(',')}
    assert cites <= set(re.findall(r'\\bibitem\{([^}]+)\}', latex)), 'cite without bibitem'
    for bad in ('[[', '\x00', 'IMAGE SUGGESTION'):
        assert bad not in latex, f'{bad!r} in the LaTeX'


def column_text(data, mode):
    """The PDF's characters in reading order, column by column, with no whitespace."""
    import pdfplumber
    mid = PDF_SPECS[mode]['page'][0] / 2
    out = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            chars = [c for c in page.chars if c['text'].strip()]
            col = (lambda c: int(c['x0'] >= mid)) if mode == 'IEEE' else (lambda c: 0)
            chars.sort(key=lambda c: (col(c), round(c['top']), c['x0']))
            out.append(''.join(c['text'] for c in chars))
    return ''.join(out)
