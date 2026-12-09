"""
Server-side paper formatting: the single source of truth for LaTeX output.

    template = get_template(paper['formatting_mode'])
    rendered = template.render(bundle)

IEEE (IEEEtran) and Springer LNCS (llncs) are implemented. ACM and ELSEVIER
are real enum members but raise UnsupportedFormat rather than returning
look-alike output.
To add one: write core/formatting/<name>.py with a Template subclass and
register it in TEMPLATES.
"""

from .base import PaperBundle, RenderedPaper, Template
from .ieee import IEEETemplate
from .springer import SpringerTemplate

# Mirrors public.formatting_mode.
FORMATTING_MODES = ('IEEE', 'SPRINGER', 'ACM', 'ELSEVIER')

TEMPLATES = {
    IEEETemplate.mode: IEEETemplate,
    SpringerTemplate.mode: SpringerTemplate,
}


class UnsupportedFormat(Exception):
    def __init__(self, mode):
        self.mode = mode
        super().__init__(f'{mode} formatting is not yet supported. Supported: {", ".join(TEMPLATES)}.')


def get_template(mode):
    if mode not in FORMATTING_MODES:
        raise ValueError(f'unknown formatting mode {mode!r}; expected one of {", ".join(FORMATTING_MODES)}')
    if mode not in TEMPLATES:
        raise UnsupportedFormat(mode)
    return TEMPLATES[mode]()


__all__ = ['FORMATTING_MODES', 'TEMPLATES', 'PaperBundle', 'RenderedPaper', 'Template',
           'UnsupportedFormat', 'get_template']
