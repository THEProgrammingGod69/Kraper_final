"""
What a template receives and what it must return.

A template owns document structure (class, preamble, author block, how the
abstract/keywords/bibliography are set). Turning the model's text into LaTeX
is shared (core/formatting/latex.py), so every template escapes and converts
text the same way. Adding a format = one new file subclassing Template.
"""

from dataclasses import dataclass, field

from config.sections import SECTIONS


@dataclass
class PaperBundle:
    """Everything formatting needs, loaded for one owned paper (core/db.load_paper_bundle)."""
    paper: dict
    authors: list          # paper_authors rows, position order
    sections: list         # paper_sections rows, display order
    references: list       # paper_references rows, position order
    assets: list           # paper_assets rows
    figures: list = field(default_factory=list)   # Model III items (generation_metadata.figures.items)

    def section(self, key):
        return next((s for s in self.sections if s['section_key'] == key and (s.get('content') or '').strip()), None)

    def body_sections(self):
        """Sections with text, in canonical order, excluding the front/back matter keys."""
        special = {'abstract', 'keywords', 'references'}
        return [row for s in SECTIONS if s.key not in special and (row := self.section(s.key))]


@dataclass
class RenderedPaper:
    latex: str                                     # the complete, compilable document
    sections: dict = field(default_factory=dict)   # section_key -> that section's LaTeX fragment
    figures: list = field(default_factory=list)    # uploaded figures the document includes
    warnings: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)


class Template:
    mode = None            # the papers.formatting_mode value this template serves
    name = None

    def render(self, bundle: PaperBundle) -> RenderedPaper:
        raise NotImplementedError
