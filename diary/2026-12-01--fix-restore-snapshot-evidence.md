# Keeping preview sources and checking where windows landed

Retention used to search the *contents* of previews for snapshot references. The HTML and SVG
renderers name their source in the **filename**; their bodies need not repeat the digest. A fixture
now keeps two older snapshots referenced only by those filenames while deleting two unreferenced
peers. When all capture days fit the retention window, there is nothing to delete. On a fabricated
one-day store with 24 receipts, the same prune went from reading 24 reference files to reading none.

For workspace-only restore, a move acknowledgment is not evidence that the window landed. Query
windows and workspace indices once after the moves. A missing window or wrong index stays
`placement-unconfirmed`; do not focus, retry, or repair. The observations are not atomic and say
nothing about where the window goes afterward. A missing saved tile size means no width request.

Treat private Store pointers and optional agent metadata differently: an ambiguous pointer must
stop selection, whereas a malformed transcript line is not a reason to lose a whole capture.
Bound the optional reads, skip unusable records, and keep the last usable title. All these cases
were exercised with fabricated files and transports, not a running desktop.
