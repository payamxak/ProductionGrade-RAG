import os
from secrets import token_urlsafe
from time import monotonic
from uuid import uuid4

from gevent import sleep
from locust import HttpUser, between, task
from locust.exception import StopUser

API = os.environ.get("ATLASRAG_LOAD_API_PREFIX", "/api/v1")


class WorkspaceUser(HttpUser):
    wait_time = between(0.4, 0.9)

    def on_start(self) -> None:
        slug = f"load-{uuid4().hex[:12]}"
        login = {"email": f"{slug}@example.com", "password": token_urlsafe(24)}
        self.expect(
            self.client.post(f"{API}/auth/register", json={**login, "display_name": slug}), 201
        )
        access = self.expect(self.client.post(f"{API}/auth/login", json=login), 200)["access_token"]
        self.client.headers["Authorization"] = f"Bearer {access}"
        workspace = self.expect(
            self.client.post(f"{API}/workspaces", json={"slug": slug, "name": slug}), 201
        )
        self.workspace = f"{API}/workspaces/{workspace['id']}"
        job = self.expect(
            self.client.post(
                f"{self.workspace}/documents",
                name="setup upload",
                files={"file": ("seed.txt", b"Blue permits are issued in May.", "text/plain")},
            ),
            202,
        )["job_id"]
        deadline = monotonic() + 20
        while monotonic() < deadline:
            status = self.expect(
                self.client.get(f"{self.workspace}/jobs/{job}", name="setup job polling"), 200
            )["status"]
            if status == "succeeded":
                break
            if status in {"failed", "cancelled"}:
                raise StopUser
            sleep(0.25)
        else:
            raise StopUser

    @staticmethod
    def expect(response, status: int) -> dict:
        if response.status_code != status:
            raise StopUser
        return response.json()

    @task(3)
    def query(self) -> None:
        with self.client.post(
            f"{self.workspace}/query",
            name="query",
            catch_response=True,
            json={
                "question": "When are blue permits issued?",
                "retrieval_config": {"mode": "hybrid"},
            },
        ) as response:
            if response.status_code == 200 and not response.json()["citations"]:
                response.failure("Expected a grounded response")

    @task
    def upload(self) -> None:
        self.client.post(
            f"{self.workspace}/documents",
            name="upload",
            files={
                "file": (
                    "fixture.txt",
                    f"Controlled fixture {uuid4()}. ".encode() * 16,
                    "text/plain",
                )
            },
        )
