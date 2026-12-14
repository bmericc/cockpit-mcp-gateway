"""Configured local timestamps with an explicit UTC offset."""
from datetime import datetime

import settings


def now() -> str:
    return datetime.now(settings.TIMEZONE).isoformat(sep=" ", timespec="seconds")
