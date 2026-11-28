"""Small SQL snippet builders shared by the evaluator and autolist buckets."""

from __future__ import annotations


class SqlFragmentError(ValueError):
    """Refusing to embed an unsafe SQL string literal."""


def sql_string_literal(value: str) -> str:
    """Return a single-quoted SQL string literal for a trusted identifier token."""
    if not value.replace("_", "").isalnum():
        raise SqlFragmentError(f"refusing unsafe identifier {value!r}")
    return "'" + value + "'"


def eav_scalar_subquery(field_name: str) -> str:
    """Correlated subquery reading one effective scalar for the current track.

    ``track_effective`` serves the user's own value first (issue #7880), then
    the stored ``track_fields`` value.
    """
    return (
        "(SELECT json_extract(tf.value_json, '$') FROM track_effective tf "
        "WHERE tf.stable_id = tracks.stable_id AND tf.field_name = "
        f"{sql_string_literal(field_name)} LIMIT 1)"
    )


__all__ = ["SqlFragmentError", "eav_scalar_subquery", "sql_string_literal"]
