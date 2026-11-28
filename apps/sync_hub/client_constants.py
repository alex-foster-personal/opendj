"""Shared batch and settle limits for the spoke sync client stack."""

#: Rows per ``POST /push``. Each request opens a hub connection and commits
#: its own write transaction, and every commit rewrites the same index and
#: changelog pages, so 200 rows per request cost a 10,000-track first sync
#: 100 hub commits (LIBM-120 L6 round 6). At 1,000 the largest body of that
#: fixture's first offer is 0.63 MB, and one request's write transaction
#: stays well under the hub's busy timeout. Rows are not all that narrow, so
#: a batch also closes at :data:`apps.sync_hub.client_transport_ops.PUSH_BODY_MAX_BYTES`, and a push the proxy
#: refuses as too large (413) is halved and re-sent.
PUSH_BATCH_ROWS: int = 1_000

#: Changelog entries per ``GET /pull``. Above the hub's own default (500) for
#: the same reason as the push; below
#: :data:`apps.sync_hub.identity_verdicts.CFG.ELECT_LIBRARY_AFTER_VERDICTS`
#: (2,000), so one page of tracks never elects the whole library, and within
#: the hub's ``MAX_PULL_LIMIT``.
PULL_LIMIT: int = 1_000

#: Total push -> pull rounds one ``run_sync`` will run before it gives up
#: settling. One initial round plus up to two SETTLE rounds (round 3 finding
#: R6): a digest mismatch that the fence still explains as movement re-runs
#: the round trip until the fence stops moving, and only a mismatch that
#: OUTLASTS the bound while still moving raises :class:`SyncStillMoving`.
#: Round 3 settled exactly once, so a fleet writing across two round trips
#: raised the corruption alarm on ordinary concurrency.
MAX_ROUNDS: int = 3

#: Thread-name prefix of the worker :func:`apps.sync_hub.client_orchestration._digests` fetches the hub digest
#: on, so a leaked worker is findable by name.
DIGEST_WORKER_PREFIX: str = "cloudsync-hub-digest"
