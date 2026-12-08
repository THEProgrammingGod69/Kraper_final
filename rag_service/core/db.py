"""
Storage facade. Everything imports `from core import db` and calls db.<fn>;
this module forwards to the active backend:

  * core/db_supabase.py - SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY are set
                          (durable storage, sign-in required)
  * core/local_store.py - otherwise: guest mode, JSON files on local disk

Both expose the same functions and raise the same exceptions (core/db_errors.py).
"""

from config.settings import settings
from core.db_errors import PaperLimitError, PaperNotFound  # noqa: F401

if settings.storage_mode == 'supabase':
    from core import db_supabase as _backend
else:
    from core import local_store as _backend

MODE = settings.storage_mode


def __getattr__(name):
    return getattr(_backend, name)
