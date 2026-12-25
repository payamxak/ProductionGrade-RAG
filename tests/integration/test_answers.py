from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_documents import upload
from test_identity import account, create_workspace

from atlasrag.config import Settings
from atlasrag.db.models import Citation, Message
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.generation import ExtractiveGenerator, HistoryItem, ProviderResult
from atlasrag.retrieval import Evidence
from atlasrag.storage import LocalStorage
from atlasrag.worker import Worker

pytestmark = pytest.mark.integration


class RecordingGenerator(ExtractiveGenerator):
    def __init__(self) -> None:
        super().__init__("test-extractive")
        self.calls: list[Sequence[Evidence]] = []

    def generate(
        self,
        question: str,
        evidence: Sequence[Evidence],
        history: Sequence[HistoryItem],
    ) -> ProviderResult:
        self.calls.append(evidence)
        return super().generate(question, evidence, history)


def test_grounded_query_and_no_cross_tenant_evidence(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _owner_id, owner = account(client, "owner")
    _outsider_id, outsider = account(client, "outsider")
    workspace = create_workspace(client, owner, "answers")
    private = create_workspace(client, outsider, "private")
    original = b"# Permits\nBlue permits are issued in May."
    doc = upload(client, workspace, owner, "permits.md", original, "text/markdown").json()
    secret = upload(
        client,
        private,
        outsider,
        "private.txt",
        b"Blue permits are issued in December with secret codes.",
    ).json()
    settings = Settings(embedding_provider="hashing", app_env="test")
    engine = make_engine(migrated_url)
    try:
        worker = Worker(make_sessions(engine), LocalStorage(tmp_path), settings)
        assert worker.step() and worker.step()
        generator = RecordingGenerator()
        client.app.state.generator = generator
        question = {"question": "When are blue permits issued?"}
        result = client.post(f"{workspace}/query", headers=owner, json=question)
        assert result.status_code == 200, result.text
        answer = result.json()
        assert answer["answer"] == "Blue permits are issued in May. [1]"
        assert not answer["insufficient_evidence"]
        assert len(generator.calls) == 1 and len(generator.calls[0]) == 1
        sources = generator.calls[0]
        (citation,) = answer["citations"]
        assert citation["document_id"] == doc["document_id"]
        assert citation["chunk_id"] == str(sources[0].chunk_id)
        assert citation["quote"] in original.decode() and citation["section_title"] == "Permits"
        assert answer["request_id"] == result.headers["X-Request-ID"]
        assert client.post(f"{private}/query", headers=owner, json=question).status_code == 404
        assert (
            client.post(
                f"{workspace}/query",
                headers=owner,
                json={**question, "document_ids": [secret["document_id"]]},
            ).status_code
            == 404
        )
        assert len(generator.calls) == 1
        no_match = client.post(
            f"{workspace}/query",
            headers=owner,
            json={
                "question": "What is the temperature on Mars?",
                "retrieval_config": {"mode": "lexical"},
            },
        )
        assert no_match.status_code == 200 and no_match.json()["insufficient_evidence"]
        assert no_match.json()["citations"] == []
        assert len(generator.calls) == 1
        with make_sessions(engine)() as db:
            messages = list(db.scalars(select(Message)))
            assert len(messages) == 4
            assert db.scalars(select(Citation)).one().quoted_text == citation["quote"]
    finally:
        engine.dispose()
