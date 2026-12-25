from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_documents import upload
from test_identity import account, create_workspace

from atlasrag.config import Settings
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.embeddings import HashingEmbedder
from atlasrag.main import create_app
from atlasrag.retrieval import Evidence, Retriever
from atlasrag.storage import LocalStorage
from atlasrag.worker import Worker

pytestmark = pytest.mark.integration


class ReverseReranker:
    def rerank(self, query: str, candidates: list[Evidence]) -> list[Evidence]:
        assert query
        return list(reversed(candidates))


def test_search_modes_filters_and_tenant_boundaries(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _alice_id, alice = account(client, "alice")
    _bob_id, bob = account(client, "bob")
    workspace = create_workspace(client, alice, "searchable")
    other = create_workspace(client, bob, "private")
    primary = upload(
        client,
        workspace,
        alice,
        "public.md",
        b"# Policies\nStaff have blue permits.",
        "text/markdown",
    ).json()
    secondary = upload(
        client, workspace, alice, "other.txt", b"The gold badges cover deliveries."
    ).json()
    secret = upload(
        client, other, bob, "restricted.txt", b"Staff have blue permits and violet codes."
    ).json()
    engine = make_engine(migrated_url)
    settings = Settings(
        database_url=migrated_url,
        app_env="test",
        embedding_provider="hashing",
        local_storage_path=tmp_path,
        vector_metric="l2",
        reranker_enabled=True,
    )
    try:
        worker = Worker(make_sessions(engine), LocalStorage(tmp_path), settings)
        for _ in range(3):
            assert worker.step()
    finally:
        engine.dispose()
    for mode in ("lexical", "vector", "hybrid"):
        response = client.post(
            f"{workspace}/search",
            headers=alice,
            json={
                "question": '"blue permits"',
                "retrieval_config": {"mode": mode},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["results"][0]["document_id"] == primary["document_id"]
        assert secret["document_id"] not in {row["document_id"] for row in result["results"]}
        top = result["results"][0]
        assert (top["lexical_rank"] == 1) == (mode != "vector")
        assert (top["vector_rank"] == 1) == (mode != "lexical")
        assert (top["distance"] is not None) == (mode != "lexical")
        denied = client.post(
            f"{workspace}/search",
            headers=alice,
            json={
                "question": "codes",
                "document_ids": [secret["document_id"]],
                "retrieval_config": {"mode": mode},
            },
        )
        assert denied.status_code == 404
    assert (
        client.post(f"{other}/search", headers=alice, json={"question": "codes"}).status_code == 404
    )
    filters = client.post(
        f"{workspace}/search",
        headers=alice,
        json={
            "question": "permit",
            "extension": "md",
            "section_title": "Policies",
            "document_ids": [primary["document_id"]],
        },
    ).json()
    assert filters["results"][0]["document_id"] == primary["document_id"]
    app = create_app(settings)
    app.state.retriever = Retriever(settings, HashingEmbedder(), reranker=ReverseReranker())
    with TestClient(app) as reranking:
        response = reranking.post(
            f"{workspace}/search", headers=alice, json={"question": "blue permits"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["retrieval_summary"]["reranker"] == "applied"
        assert response.json()["results"][0]["document_id"] == secondary["document_id"]
    assert (
        client.delete(f"{workspace}/documents/{primary['document_id']}", headers=alice).status_code
        == 204
    )
    result = client.post(f"{workspace}/search", headers=alice, json={"question": "blue permits"})
    assert primary["document_id"] not in {row["document_id"] for row in result.json()["results"]}
