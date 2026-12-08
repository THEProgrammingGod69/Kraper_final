"""Logging setup: plain lines to stdout at INFO, which Render captures."""

import logging
import sys


def configure_logging(level: int = logging.INFO) -> None:
    # Windows consoles default to cp1252; prose with arrows or accents must not crash a log call.
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        except (ValueError, OSError):
            pass
    logging.basicConfig(
        stream=sys.stdout,
        level=level,
        format='%(asctime)s %(levelname)s [%(name)s] %(message)s',
        force=True,
    )
    # Third-party clients are chatty at INFO (one line per HTTP request).
    for noisy in ('httpx', 'httpcore', 'urllib3', 'huggingface_hub', 'fastembed'):
        logging.getLogger(noisy).setLevel(logging.WARNING)
