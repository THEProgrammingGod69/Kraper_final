"""
Normalise what the section model writes before it is saved.

Small models wrap their answer in chatter ("Here is the Abstract section of the
research paper:"), repeat the section title, label the parts of a structured
abstract ("Background: ...", "Problem: ..."), or tack a reference list on the
end. None of that belongs in an IEEE or Springer paper, and all of it breaks
the layout, so it is removed here, once, right after generation. The renderers
call the same functions again on stored text, so papers saved before this
existed are shown cleanly too.
"""

import re

_PREAMBLE = re.compile(
    r'^\s*(?:\*\*)?\s*(?:sure|certainly|okay|ok|of course|absolutely)?[,!.\s]*'
    r'(?:here\s+is|here\'s|here\s+are|below\s+is|below\s+are|the\s+following\s+is|this\s+is|i\s+have\s+written|i\'ve\s+written)\b'
    r'[^\n]{0,160}?(?::|\.)?\s*(?:\*\*)?\s*$', re.I)
_TRAILER = re.compile(
    r'^\s*(?:\*\*)?\s*(?:note|notes|word\s+count|i\s+hope|let\s+me\s+know|feel\s+free|please\s+note|'
    r'this\s+(?:section|abstract)\s+(?:is|has|contains)|\(?\s*word\s+count)\b', re.I)
_REF_HEADER = re.compile(r'^\s*(?:#+\s*)?(?:\*\*)?\s*(?:references|bibliography|works\s+cited)\s*:?\s*(?:\*\*)?\s*$', re.I)
# "Background:", "**Problem:**", "Results —" at the start of a line or a sentence.
_ABSTRACT_LABEL = re.compile(
    r'(?:^|(?<=[.!?]\s))(?:\*\*)?\s*(?:background|context|problem(?:\s+statement)?|objectives?|aims?|purpose|'
    r'methods?|methodology|approach|design|results?|findings|outcomes?|conclusions?|implications?|'
    r'significance|contributions?|impact)\s*(?:\*\*)?\s*(?::|\s[—–-]\s|[—–])\s*(?:\*\*)?\s*', re.I)
_LEADING_LABEL = re.compile(r'^\s*(?:abstract|keywords|index\s+terms)\s*(?:[:.—–-]|\s-)\s*', re.I)
_SMALL_WORDS = {'a', 'an', 'the', 'and', 'but', 'or', 'nor', 'for', 'so', 'yet', 'as', 'at', 'by', 'in',
                'of', 'off', 'on', 'per', 'to', 'up', 'via', 'vs', 'vs.'}


def _norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def _is_heading_echo(line, heading):
    bare = re.sub(r'^[#*\s]+|[*:\s.]+$', '', line).strip()
    bare = re.sub(r'^(?:[IVX]+|\d+)[.)]?\s+', '', bare)
    return _norm(bare) in {_norm(heading), _norm(heading + ' section'), _norm('the ' + heading)}


def strip_chatter(text, heading=''):
    """Drop model preambles, a repeated section title, trailing notes and a stray reference list."""
    lines = (text or '').replace('\r\n', '\n').replace('\x00', '').strip().splitlines()
    while lines:
        first = lines[0].strip()
        if not first or _PREAMBLE.match(first) or (heading and _is_heading_echo(first, heading)):
            lines.pop(0)
            continue
        break
    # A reference list (the registry builds the real one) and trailing notes.
    for i, line in enumerate(lines):
        if _REF_HEADER.match(line) and i > 0:
            lines = lines[:i]
            break
    while lines and (not lines[-1].strip() or _TRAILER.match(lines[-1])):
        lines.pop()
    return '\n'.join(lines).strip()


def clean_abstract(text):
    """One justified paragraph: no labels, no headings, no bullets, no citations."""
    text = strip_chatter(text, 'Abstract')
    text = _LEADING_LABEL.sub('', text)
    parts = []
    for line in text.splitlines():
        line = line.strip()
        if not line or re.fullmatch(r'[#*\s-]+', line):
            continue
        line = re.sub(r'^\s*(?:[-*•]|\d+[.)])\s+', '', line)
        line = re.sub(r'^#+\s*', '', line)
        line = _ABSTRACT_LABEL.sub('', line).strip()
        if not line:
            continue
        if re.fullmatch(r'\*\*[^*]+\*\*:?', line):      # a bold label on its own line
            continue
        if parts and not re.search(r'[.!?]["\')]?$', parts[-1]):
            parts[-1] = parts[-1].rstrip(',;:') + '.'
        parts.append(line)
    out = ' '.join(parts)
    out = re.sub(r'\s*\[\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*\]', '', out)    # IEEE abstracts cite nothing
    out = out.replace('**', '')
    out = re.sub(r'\s{2,}', ' ', out).strip()
    if out and out[-1] not in '.!?':
        out += '.'
    return out


def _keyword_case(term, first):
    words = term.split()
    out = []
    for i, w in enumerate(words):
        core = re.sub(r'[^A-Za-z]', '', w)
        if core and (core.isupper() and len(core) > 1 or re.search(r'[a-z][A-Z]', core)):
            out.append(w)                                  # CNN, LSTM, BiLSTM, IoT
        elif first and i == 0:
            out.append(w[:1].upper() + w[1:].lower() if not re.search(r'[A-Z].*[A-Z]', w) else w)
        else:
            out.append(w.lower())
    return ' '.join(out)


def clean_keywords(text, limit=8):
    """'Keywords: A; B, C.' or a bullet list -> 'A, b, c' in IEEE index-term case."""
    text = strip_chatter(text, 'Keywords')
    text = _LEADING_LABEL.sub('', text.strip())
    text = re.sub(r'^\s*(?:keywords|index\s+terms)\s*[:—–-]*\s*', '', text, flags=re.I)
    raw = re.split(r'[,;\n·]|\s\|\s', text)
    terms, seen = [], set()
    for part in raw:
        term = re.sub(r'^[\s\-*•\d.)#]+', '', part).strip(' .*"\'`')
        term = re.sub(r'\s+', ' ', term)
        if not term or len(term) > 60 or len(term.split()) > 6:
            continue
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        terms.append(term)
    terms = terms[:limit]
    return ', '.join(_keyword_case(t, i == 0) for i, t in enumerate(terms))


def clean_section(section_key, heading, text):
    if text is None:
        return None
    if section_key == 'abstract':
        return clean_abstract(text)
    if section_key == 'keywords':
        return clean_keywords(text)
    if section_key == 'references':
        return text
    return strip_chatter(text, heading)


def title_case(title):
    """
    IEEE / Springer title capitalisation: every word capitalised except
    articles, coordinating conjunctions and short prepositions (unless first
    or last); acronyms and mixed-case words (CNN-LSTM, BiLSTM, IoT) untouched.
    """
    words = re.split(r'(\s+)', (title or '').strip())
    tokens = [w for w in words if w and not w.isspace()]
    if not tokens:
        return title or ''
    last = len(tokens) - 1
    out, idx = [], -1
    for w in words:
        if not w or w.isspace():
            out.append(w)
            continue
        idx += 1

        def fix(part, edge):
            core = re.sub(r'[^A-Za-z]', '', part)
            if not core:
                return part
            if re.search(r'[A-Z]', core[1:]) or (core.isupper() and len(core) > 1):
                return part                                   # acronym / mixed case
            lead = re.match(r'^[^A-Za-z]*', part).group()
            body = part[len(lead):]
            if not edge and body.lower().rstrip(':,.;') in _SMALL_WORDS:
                return lead + body.lower()
            return lead + body[:1].upper() + body[1:]

        edge = idx == 0 or idx == last or (out and re.search(r'[:—]\s*$', ''.join(out)))
        out.append('-'.join(fix(p, edge or j > 0) for j, p in enumerate(w.split('-'))))
    return ''.join(out)
