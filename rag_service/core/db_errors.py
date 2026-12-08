"""Exceptions shared by both storage backends (core/db_supabase.py, core/local_store.py)."""


class PaperNotFound(Exception):
    """The paper does not exist or does not belong to this user."""


class PaperLimitError(Exception):
    """The plan's saved-paper cap is reached."""
