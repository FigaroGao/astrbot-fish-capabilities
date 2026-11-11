# Evidence-bound memory relations (2026-11-11)

Adds a private, persona-scoped relation index to the existing cold archive SQLite database. LivingMemory remains unchanged. `fish_recall(operation="index_relation", source_id=..., entities="...", importance="ordinary|preference|commitment")` accepts only verified archive IDs and literal source labels. Existing agent tool selection creates links on demand; this is not automatic extraction of every historical conversation.

Search expands one hop from literal query labels or directly retrieved sources, returning at most two additional verified excerpts. Ranking uses relevance (0.65), age freshness (0.20), and category importance (0.15). Importance is not confidence or present validity. Retrieval does not increase importance. No original memories are deleted or rewritten. Existing private-context quarantine also applies to related excerpts.

Limitations: no semantic entity normalization, typed causal relationships, bulk history indexing or visualization. Existing correction machinery remains authoritative; relations return historical evidence marked current validity unverified. Candidate lookup is bounded to 2000 index rows and 30 source candidates. Model category choice is advisory, not independently verified.

Validation: 51 focused tests passed (relations, cold archive, recall bridge, corrections). Includes scope/persona isolation, nonexistent labels, ranking, one-hop bound, archive corruption, and preservation after aging. No public test messages or paid evaluation calls. Tablet baseline matched HEAD; two files backed up and plugin reload returned ok. NapCat untouched. Natural conversation usefulness still needs observation.

Rollback: checkpoint/memory-relations-20261111 and tablet memory-relations-backup-1794376785.zip. Restoring prior main.py disables the index; additive memory_links table can remain unused without losing original data.
