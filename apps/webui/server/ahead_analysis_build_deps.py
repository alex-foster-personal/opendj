"""Lazy construction dependencies for :func:`ahead_analysis.build_for_app`.

This private facade groups the app-construction imports for issue #14967 while
keeping them out of the ordinary ``ahead_analysis`` module-import path.
"""

from apps.analysis_waveform import local_waveform
from apps.shared.state import db as state_db
from apps.shared.state.ingest import tag_refresh
from apps.shared.state.writer import StateWriter
from apps.webui.server.anlz_prewarm import AnlzPrewarm
from apps.webui.server.coverage_drain_analysis import DeckGate
from apps.webui.server.rb_vendor_pkg.track_rows import bulk_rb_meta
from apps.webui.server.routes import ingest as ingest_routes

__all__ = [
    "AnlzPrewarm",
    "DeckGate",
    "StateWriter",
    "bulk_rb_meta",
    "ingest_routes",
    "local_waveform",
    "state_db",
    "tag_refresh",
]
