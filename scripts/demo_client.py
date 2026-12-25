from pathlib import Path
from secrets import token_urlsafe
from time import monotonic, sleep
from uuid import uuid4

import httpx

EVAL_ROOT = Path(__file__).resolve().parents[1] / "evals"


def response_json(response: httpx.Response, expected: int = 200) -> dict:
    if response.status_code != expected:
        raise RuntimeError(f"Expected HTTP {expected}, got {response.status_code}")
    return response.json()


def create_workspace(client: httpx.Client, purpose: str) -> str:
    slug = f"{purpose}-{uuid4().hex[:12]}"
    email = f"{slug}@example.com"
    password = token_urlsafe(24)
    credentials = {"email": email, "password": password}
    response_json(client.post("/auth/register", json={**credentials, "display_name": slug}), 201)
    tokens = response_json(client.post("/auth/login", json=credentials))
    client.headers["Authorization"] = f"Bearer {tokens['access_token']}"
    workspace = response_json(client.post("/workspaces", json={"name": slug, "slug": slug}), 201)
    return f"/workspaces/{workspace['id']}"


def upload_corpus(client: httpx.Client, workspace: str, *, timeout: float = 180) -> dict[str, str]:
    documents = {}
    pending = set()
    for path in sorted((EVAL_ROOT / "sample_documents").iterdir()):
        if path.suffix not in {".txt", ".md"}:
            continue
        mime = "text/plain" if path.suffix == ".txt" else "text/markdown"
        uploaded = response_json(
            client.post(
                f"{workspace}/documents", files={"file": (path.name, path.read_bytes(), mime)}
            ),
            202,
        )
        documents[path.name] = uploaded["document_id"]
        pending.add(uploaded["job_id"])
    deadline = monotonic() + timeout
    while pending and monotonic() < deadline:
        for job in list(pending):
            result = response_json(client.get(f"{workspace}/jobs/{job}"))
            if result["status"] == "succeeded":
                pending.remove(job)
            elif result["status"] in {"failed", "cancelled"}:
                raise RuntimeError(f"Ingestion failed: {result['last_error_code']}")
        if pending:
            sleep(0.25)
    if pending:
        raise RuntimeError("Worker did not index the demo corpus before the deadline")
    return documents
