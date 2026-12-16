"""ISO date normalisation for search filters."""

from __future__ import annotations

import datetime


def normalise_iso_date(s: str) -> str | None:
    """Return the ``YYYY-MM-DD`` date portion of *s*, or ``None`` if invalid.

    Always returns the canonical form, so alternative ISO spellings such as a
    week date become ``YYYY-MM-DD``. Accepts a bare ``YYYY-MM-DD`` string or a full ISO-8601 timestamp
    (``YYYY-MM-DDTHH:MM:SS±HH:MM``); a calendar error such as month 13
    returns ``None``.

    Examples::

        >>> normalise_iso_date("2025-04-25")
        '2025-04-25'
        >>> normalise_iso_date("2025-04-25T00:00:00+00:00")
        '2025-04-25'
        >>> normalise_iso_date("2025-13-99")
        None
        >>> normalise_iso_date("April 2025")
        None
    """
    if len(s) < 10:
        return None
    try:
        return datetime.date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        return None
