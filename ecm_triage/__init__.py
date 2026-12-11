"""ecm-triage: Grok-backed document triage that produces Content Server metadata."""

__version__ = "0.1.0"

from .config import Settings, load_settings
from .service import triage_bytes, triage_path

__all__ = ["Settings", "load_settings", "triage_bytes", "triage_path", "__version__"]
