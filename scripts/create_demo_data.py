import argparse
import json

import httpx
from demo_client import create_workspace, response_json, upload_corpus


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a demo tenant and run a grounded query.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--ingestion-timeout", type=int, default=180)
    args = parser.parse_args()
    with httpx.Client(base_url=args.base_url, timeout=30, trust_env=False) as client:
        workspace = create_workspace(client, "demo")
        upload_corpus(client, workspace, timeout=args.ingestion_timeout)
        result = response_json(
            client.post(f"{workspace}/query", json={"question": "When are blue permits issued?"})
        )
        if result["insufficient_evidence"] or not result["citations"]:
            raise RuntimeError("Demo query did not return grounded evidence")
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
