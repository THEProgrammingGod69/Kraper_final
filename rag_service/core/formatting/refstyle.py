"""
Reference-list styles shared by the PDF typesetter and the LaTeX templates.

Rows come from paper_references (core/citations.py): raw_citation is already
an IEEE string "[n] A. Author, B. Author, "Title," Venue, vol. V, no. N,
pp. P, Year."; authors is "Given Family; Given Family"; title, venue, year,
doi and url are stored separately.

IEEE keeps the stored citation; an entry without a venue gets its DOI (or
URL) so it can still be traced. Springer LNCS follows splncs04:
    Surname, I., Surname, I.: Title. Venue Vol(No), pages (Year). DOI
"""

import re

MAX_SPRINGER_AUTHORS = 6


def initials(given):
    """'Ming-Wei' -> 'M.-W.', 'John Ronald' -> 'J. R.'"""
    out = []
    for part in re.split(r'[\s.]+', (given or '').strip()):
        pieces = [p for p in part.split('-') if p and p[0].isalpha()]
        if pieces:
            out.append('-'.join(p[0].upper() + '.' for p in pieces))
    return ' '.join(out)


def citation_text(ref):
    """The stored IEEE citation without its "[n]" label."""
    return re.sub(r'^\s*\[\d+\]\s*', '', ref.get('raw_citation') or '').strip()


def ieee_tail(ref):
    """What IEEE appends after the citation: ('doi', value), ('url', value) or None."""
    raw = citation_text(ref)
    if (ref.get('venue') or '').strip():
        return None
    doi = (ref.get('doi') or '').strip()
    if doi and doi.lower() not in raw.lower():
        return 'doi', doi
    url = (ref.get('url') or '').strip()
    if not doi and url and url not in raw:
        return 'url', url
    return None


def springer_fields(ref):
    raw = citation_text(ref)
    names = [n.strip() for n in (ref.get('authors') or '').split(';') if n.strip()]
    authors = []
    for n in names:
        parts = n.split()
        authors.append(f"{parts[-1]}, {initials(' '.join(parts[:-1]))}" if len(parts) > 1 else parts[0])
    if len(authors) > MAX_SPRINGER_AUTHORS:
        authors = authors[:3] + ['et al.']
    title = (ref.get('title') or '').strip().rstrip('.')
    if not title:
        m = re.search(r'["“]([^"”]+?)[,.]?["”]', raw)
        title = m.group(1) if m else raw
    year = ref.get('year')
    if not year:
        m = re.search(r'\b(19|20)\d{2}\b', raw)
        year = m.group(0) if m else ''
    grab = lambda pat: (re.search(pat, raw).group(1) if re.search(pat, raw) else '')
    return {
        'authors': authors,
        'title': title,
        'venue': (ref.get('venue') or '').strip(),
        'volume': grab(r'vol\.\s*([\w-]+)'),
        'issue': grab(r'no\.\s*([\w-]+)'),
        'pages': grab(r'pp\.\s*([\d–-]+)'),
        'year': str(year) if year else '',
        'doi': (ref.get('doi') or '').strip(),
        'url': (ref.get('url') or '').strip(),
    }

