# API

Routes use `/api/v1` by default. Development OpenAPI is available at `/docs`. Send `Authorization: Bearer <access_token>`. Refresh replaces both tokens; logout revokes the pair. No cookies are set.

| Area | Endpoints |
| --- | --- |
| Auth | `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`; `GET /auth/me` |
| Workspace | `POST/GET /workspaces`; `GET/PATCH/DELETE /workspaces/{w}`; `GET /workspaces/{w}/audit` |
| Membership | `GET/POST /workspaces/{w}/members`; `PATCH/DELETE /workspaces/{w}/members/{user_id}` |
| Documents | `POST/GET /workspaces/{w}/documents`; `GET/DELETE .../documents/{d}`; `POST .../{d}/reprocess`; `GET .../{d}/chunks` |
| Jobs | `GET /workspaces/{w}/jobs/{j}`; `POST .../{j}/retry` and `.../{j}/cancel` |
| Search/answer | `POST /workspaces/{w}/search`; `POST /workspaces/{w}/query` |
| History | `POST/GET /workspaces/{w}/conversations`; `GET/DELETE .../conversations/{c}`; `POST .../conversations/{c}/messages`; `POST /messages/{m}/feedback` |
| Operations | `GET /admin/health/details`, `/admin/metrics/summary`, `/admin/jobs/failed` |
| Unversioned | `GET /health/live`, `/health/ready`; superuser-only `GET /metrics` |

Register with `email`, `password` (12–128 characters) and `display_name`. Workspaces take `name` and unique URL-safe `slug`. Add existing users by UUID and role. Ownership transfer takes `new_owner_user_id` and requires an active member. Upload using multipart field `file` with matching MIME; on 202 poll the returned `job_id`.

```json
{
  "question": "When are blue permits issued?",
  "document_ids": [],
  "retrieval_config": {"mode": "hybrid", "limit": 5, "rerank": false}
}
```

Query accepts optional `conversation_id` and returns `answer`, `citations`, `insufficient_evidence`, `message_id`, `retrieval_summary` and `request_id`. Search returns distances and ranks, never probabilities. Empty allowlists mean all currently authorized documents. Page, section and extension narrow results. Lists take `limit` (default 20, max 100) and `offset`. Cross-scope lookups return 404; insufficient roles in a visible workspace return 403.

```json
{"error":{"code":"validation_error","message":"Check the request fields.","fields":[]},"request_id":"example"}
```

Responses include `X-Request-ID`. Throttles include `Retry-After`. No streaming transport is implemented.
