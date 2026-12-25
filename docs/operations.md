# Operations

Use `docker compose up --build -d --wait` for PostgreSQL, Redis, migrations, API and worker. `docker compose down` preserves volumes. The application runs non-root; only the loopback API port is published. Redis is provisioned for future adapters and is unused by this release.

In production terminate HTTPS at a trusted proxy, add ingress rate and body limits, and configure forwarded headers before removing `--no-proxy-headers`. Set `ATLASRAG_APP_ENV=production` to disable public OpenAPI. Keep secrets in a secret manager; use a migration role separate from the application role. Apply migrations before rolling out new API/worker code. For provider integrations configure spend limits, residency and retention.

Scale workers only when each can see the same originals. Size the lease above practical parse and embed times. Apply OS/container resource limits and restrict parser egress. A hung embedding execution is fenced; it may require restarting the worker.

Back up database and original files together, preferably with consistent snapshots or after pausing writes. Encrypt backups and test restores in isolation. Originals cannot be recreated from the index. Reconcile aged orphan files against database keys after a grace period using a read-only inventory first. Set retention for expired sessions, old rate rows, audit records, and archived document tombstones.

`/health/live` checks the API process; `/health/ready` checks the expected migration and pgvector. Deep readiness should test a small query and queue lag. Trusted operators can grant `users.is_superuser` in a controlled database console. API scrape and admin routes require that privilege. Optional worker metrics bind only to loopback. Scrape each API process separately.

- If Compose cannot connect, enable a Linux Docker backend or follow the [native setup](development.md).
- If Alembic cannot enable vector, install the server extension and grant the migration role access. The Python package alone is insufficient.
- If the local model is unavailable, explicitly cache the matching weights and install the optional packages. Use the same configuration for API/worker and reprocess after changing models.
- Inspect scoped job status and safe error codes for document failures. Encrypted and scanned PDFs need decryption or OCR upstream.
- Reproduce the [load smoke](../evals/results/native-hashing/performance/README.md) and profile SQL with `scripts/profile_retrieval.py` after a demo evaluation.
