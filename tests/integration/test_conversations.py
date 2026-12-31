from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_documents import upload
from test_identity import account, create_workspace

from atlasrag.config import Settings
from atlasrag.db.models import Citation, Feedback, Message
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.generation import ExtractiveGenerator, HistoryItem, ProviderResult
from atlasrag.retrieval import Evidence
from atlasrag.storage import LocalStorage
from atlasrag.worker import Worker

pytestmark = pytest.mark.integration


class HistoryRecorder(ExtractiveGenerator):
    def __init__(self) -> None:
        super().__init__("history-test")
        self.history: list[list[str]] = []

    def generate(
        self,
        question: str,
        evidence: Sequence[Evidence],
        history: Sequence[HistoryItem],
    ) -> ProviderResult:
        assert all(item.role == "user" for item in history)
        self.history.append([item.content for item in history])
        return super().generate(question, evidence, history)


def test_conversation_isolation_pagination_history_and_feedback(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _owner_id, owner = account(client, "owner")
    member_id, member = account(client, "member")
    workspace = create_workspace(client, owner, "conversation")
    assert (
        client.post(
            f"{workspace}/members", headers=owner, json={"user_id": member_id, "role": "viewer"}
        ).status_code
        == 201
    )
    document_id = upload(
        client, workspace, owner, content=b"Blue permits are issued in May."
    ).json()["document_id"]
    settings = Settings(embedding_provider="hashing", app_env="test")
    engine = make_engine(migrated_url)
    try:
        worker = Worker(make_sessions(engine), LocalStorage(tmp_path), settings)
        assert worker.step()
        app = client.app
        assert isinstance(app, FastAPI)
        generator = HistoryRecorder()
        app.state.generator = generator
        root = f"{workspace}/conversations"
        response = client.post(root, headers=member, json={"title": "Permit history"})
        assert response.status_code == 201, response.text
        conversation_id = response.json()["id"]
        path = f"{root}/{conversation_id}"
        questions = [f"When are blue permits issued? Turn {index}" for index in range(5)]
        for question in questions:
            reply = client.post(f"{path}/messages", headers=member, json={"question": question})
            assert reply.status_code == 200, reply.text
            assert reply.json()["conversation_id"] == conversation_id
        assert generator.history[0] == []
        assert generator.history[-1] == questions[1:4]
        assert client.get(root, headers=owner).json() == []
        assert client.get(path, headers=owner).status_code == 404
        assert client.delete(path, headers=owner).status_code == 404
        assert (
            client.post(
                f"{workspace}/query",
                headers=owner,
                json={
                    "conversation_id": conversation_id,
                    "question": questions[0],
                },
            ).status_code
            == 404
        )
        history = client.get(path, headers=member, params={"offset": 8, "limit": 2}).json()
        user_message, assistant = history["messages"]
        assert (user_message["position"], assistant["position"]) == (9, 10)
        assert assistant["citations"][0]["document_id"] == document_id
        assert "prompt_version" not in assistant
        feedback = f"/api/v1/messages/{assistant['id']}/feedback"
        assert client.post(feedback, headers=owner, json={"rating": "negative"}).status_code == 404
        first = client.post(feedback, headers=member, json={"rating": "positive"})
        second = client.post(
            feedback, headers=member, json={"rating": "negative", "reason": "needs more evidence"}
        )
        assert first.status_code == second.status_code == 200
        assert first.json()["id"] == second.json()["id"]
        assert second.json()["rating"] == "negative"
        rated_history = client.get(path, headers=member, params={"offset": 8, "limit": 2}).json()
        assert rated_history["messages"][0]["feedback_rating"] is None
        assert rated_history["messages"][1]["feedback_rating"] == "negative"
        assert (
            client.post(
                f"/api/v1/messages/{user_message['id']}/feedback",
                headers=member,
                json={"rating": "negative"},
            ).status_code
            == 409
        )
        assert (
            client.delete(f"{workspace}/documents/{document_id}", headers=owner).status_code == 204
        )
        assert client.get(path, headers=member).json()["messages"][1]["citations"]
        assert client.delete(path, headers=member).status_code == 204
        assert client.get(path, headers=member).status_code == 404
        with engine.connect() as connection:
            for model in (Feedback, Message, Citation):
                assert connection.scalar(select(func.count()).select_from(model)) == 0
    finally:
        engine.dispose()
