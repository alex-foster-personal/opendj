"""B2B Link verbs of ``opendj`` (``b2b_*``, ``link_*``), dispatched in one place.

Kept out of ``__main__`` so its standalone dispatch stays under its branch cap.
Each verb's own module parses its arguments; this module only routes the head.
"""

from __future__ import annotations

import argparse

#: Verbs served by :func:`apps.opendj_cli.link_cli.run_verb`.
LINK_CLI_VERBS: frozenset[str] = frozenset(
    {
        "link_clock",
        "b2b_peer",
        "link_transports",
        "link_continuity",
        "b2b_shout",
        "b2b_cursor",
        "b2b_pair",
        "b2b_internet",
        "b2b_demo",
        "b2b_multicast",
        "link_relay",
        "b2b_room",
        "b2b_partner_audio",
    }
)
NEARBY_VERB: str = "b2b_nearby"
USB_VERB: str = "b2b_usb"
BOOTH_VERB: str = "b2b_booth"

B2B_COMMANDS: frozenset[str] = LINK_CLI_VERBS | {NEARBY_VERB, USB_VERB, BOOTH_VERB}


def run(head: str, rest: list[str], args: argparse.Namespace) -> int:
    """Run one B2B verb; ``head`` must be in :data:`B2B_COMMANDS`."""
    if head in LINK_CLI_VERBS:
        from apps.opendj_cli import link_cli

        return link_cli.run_verb(head, rest, as_json=args.json, lock=args.lock)
    if head == NEARBY_VERB:
        from apps.opendj_cli import b2b_nearby_cli

        return b2b_nearby_cli.run(rest, as_json=args.json, lock=args.lock)
    if head == USB_VERB:
        from apps.opendj_cli import b2b_usb_cli

        return b2b_usb_cli.run(rest, as_json=args.json, lock=args.lock)
    if head == BOOTH_VERB:
        from apps.opendj_cli import b2b_booth_cli

        return b2b_booth_cli.run(rest, as_json=args.json, lock=args.lock)
    raise ValueError(f"not a B2B verb: {head!r}")
