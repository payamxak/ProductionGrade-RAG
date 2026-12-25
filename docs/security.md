# Security and privacy

AtlasRAG treats authenticated clients, uploaded files, retrieved content and any external provider response as untrusted. Both retrievers scope SQL by active documents, workspace and membership before ranking. Composite tenant foreign keys protect relationships. Database RLS is not enabled.

| Capability | Owner | Admin | Member | Viewer |
| --- | --- | --- | --- | --- |
| Read/search/query; manage own history | Yes | Yes | Yes | Yes |
| Upload, delete/reprocess own documents | Yes | Yes | Yes | No |
| Manage other documents, chunks and jobs | Yes | Yes | No | No |
| Manage members/viewers and inspect audit | Yes | Yes | No | No |
| Assign admins, transfer ownership and archive | Yes | No | No | No |

Platform superusers can access aggregate operations and failed job metadata. Workspace admins cannot see another user's conversation, and platform privilege does not override ordinary workspace checks.

Argon2id hashes passwords. Independently random opaque access and refresh credentials are revocable and stored only as digests. Refresh rotates both. Fixed PostgreSQL windows limit authentication by client IP and (login only) normalized account; upload/search/query are limited by user. Bursts can cross a bucket boundary; add ingress rate limits in production. Use HTTPS and trusted proxy configuration. Keep the environment file private and never reuse Compose development credentials elsewhere.

Uploads use generated paths, size and quota limits, checksums, MIME and signatures. DOCX archive limits and a timed parser subprocess mitigate resource abuse. Linux additionally caps parser address space. The child receives file bytes over stdin and does not inherit deployment credentials. These controls do not replace malware scanning, OS identity isolation, network restrictions or container resource budgets for hostile uploads.

Evidence and history are untrusted. The generator has no application tools or credential access. External compatible endpoints receive authorized excerpts and prior questions only when explicitly enabled. Review provider residency and retention first. Citation validation reconstructs claims and metadata from the selected evidence; it cannot certify source truth or semantic relevance. Calls already in flight cannot be recalled.

Logs contain server-generated request IDs, route templates, statuses and timings, not tokens, bodies, query strings or raw exceptions. Metrics use bounded labels. Documents become inaccessible before original cleanup. Previously authorized conversation snapshots retain excerpts until the conversation or workspace is deleted. Backups and external providers have separate retention.
