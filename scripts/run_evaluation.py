import argparse
import csv
import json
import os
import platform
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from statistics import mean
from time import perf_counter

import httpx
from demo_client import EVAL_ROOT, create_workspace, response_json, upload_corpus

from atlasrag.config import Settings
from atlasrag.evaluation import QuestionCase, load_cases, percentile, rank_metrics

SETTINGS_FIELDS = {
    "chunk_strategy",
    "chunk_tokens",
    "chunk_overlap",
    "embedding_provider",
    "embedding_device",
    "lexical_search_language",
    "vector_metric",
    "lexical_top_k",
    "vector_top_k",
    "fusion_k",
    "reranker_enabled",
    "rerank_top_k",
    "reranker_model_id",
    "reranker_revision",
    "final_context_top_k",
    "max_context_tokens",
}


def labels(results: list[dict], relevant: set[str]) -> list[str | None]:
    ranked: list[str | None] = []
    for result in results:
        name = result["document_name"]
        section = f"{name}#{result['section_title']}"
        ranked.append(section if section in relevant else name if name in relevant else None)
    return ranked


def document_chunks(
    client: httpx.Client,
    workspace: str,
    documents: dict[str, str],
) -> dict[str, tuple[str, dict]]:
    chunks = {}
    for doc_id in documents.values():
        path = f"{workspace}/documents/{doc_id}/chunks"
        offset = 0
        while True:
            response = client.get(path, params={"limit": 100, "offset": offset})
            response.raise_for_status()
            batch = response.json()
            chunks.update({item["id"]: (doc_id, item) for item in batch})
            if len(batch) < 100:
                break
            offset += 100
    return chunks


def score_answer(
    case: QuestionCase,
    answer: dict,
    chunks: dict[str, tuple[str, dict]],
) -> dict:
    citations = answer["citations"]
    permitted_ids = set(answer["retrieval_summary"]["context_chunk_ids"])
    valid = 0
    for citation in citations:
        key = citation["chunk_id"]
        if key not in chunks or key not in permitted_ids:
            continue
        doc_id, chunk = chunks[key]
        marker = f"[{citation['citation_index']}]"
        if (
            citation["document_id"] == doc_id
            and citation["page_number"] == chunk["page_number"]
            and citation["section_title"] == chunk["section_title"]
            and bool(citation["quote"])
            and citation["quote"] in chunk["text"]
            and marker in answer["answer"]
        ):
            valid += 1
    text = answer["answer"].casefold()
    expected = case.expected_answer_points
    expected_hits = sum(point.casefold() in text for point in expected)
    cited_relevance = set(labels(citations, set(case.relevant_sources))) - {None}
    return {
        "valid_citations": valid,
        "returned_citations": len(citations),
        "evidence_coverage": len(cited_relevance) / len(case.relevant_sources)
        if case.relevant_sources
        else None,
        "expected_point_coverage": expected_hits / len(expected) if expected else None,
        "success": (
            not answer["insufficient_evidence"]
            and valid == len(citations)
            and valid > 0
            and expected_hits == len(expected)
            if case.answerable
            else answer["insufficient_evidence"] and not citations
        ),
        "answer_latency_ms": answer["latency_ms"],
        "usage": answer["usage"],
    }


def summarize(rows: list[dict]) -> dict:
    answered = [row for row in rows if row["answerable"]]
    unanswerable = [row for row in rows if not row["answerable"]]
    valid = sum(row["valid_citations"] for row in rows)
    total = sum(row["returned_citations"] for row in rows)
    latency = [row["search_latency_ms"] for row in rows]
    usage = [row["usage"] for row in rows if row["usage"] is not None]
    return {
        **{
            key: mean(row[key] for row in answered)
            for key in ("recall", "precision", "mrr", "ndcg", "hit_rate", "evidence_coverage")
        },
        "answer_success": mean(row["success"] for row in answered),
        "unanswerable_abstention": mean(row["success"] for row in unanswerable),
        "citation_validity": valid / total if total else None,
        "valid_citations": valid,
        "returned_citations": total,
        "search_p50_ms": percentile(latency, 0.50),
        "search_p95_ms": percentile(latency, 0.95),
        "search_p99_ms": percentile(latency, 0.99),
        "answer_p95_ms": percentile([row["answer_latency_ms"] for row in rows], 0.95),
        "reported_token_usage": {
            key: sum(item[key] for item in usage) for key in ("prompt_tokens", "completion_tokens")
        }
        if usage
        else None,
    }


def run(
    client: httpx.Client,
    workspace: str,
    cases: list[QuestionCase],
    chunks: dict,
    cutoff: int,
    include_reranker: bool,
) -> tuple[dict, list[dict], str, str]:
    modes = [("lexical", False), ("vector", False), ("hybrid", False)]
    if include_reranker:
        modes.append(("hybrid", True))
    runs = {}
    details = []
    model, embedder = "", ""
    for mode, rerank in modes:
        name = "hybrid+reranker" if rerank else mode
        rows = []
        for case in cases:
            data = {
                "question": case.question,
                "retrieval_config": {"mode": mode, "limit": cutoff, "rerank": rerank},
            }
            start = perf_counter()
            search = response_json(client.post(f"{workspace}/search", json=data))
            search_ms = (perf_counter() - start) * 1000
            if (
                rerank
                and search["results"]
                and search["retrieval_summary"]["reranker"] != "applied"
            ):
                raise RuntimeError("Reranker baseline requested but the reranker was not applied")
            response = response_json(client.post(f"{workspace}/query", json=data))
            relevant = set(case.relevant_sources)
            ranks = (
                asdict(rank_metrics(labels(search["results"], relevant), relevant, cutoff))
                if relevant
                else {}
            )
            model = response["model"]
            embedder = search["retrieval_summary"]["embedding_model"]
            rows.append(
                {
                    "mode": name,
                    "id": case.id,
                    "answerable": case.answerable,
                    **ranks,
                    **score_answer(case, response, chunks),
                    "search_latency_ms": search_ms,
                }
            )
        runs[name] = summarize(rows)
        details.extend(rows)
    return runs, details, model, embedder


def reports(output: Path, report: dict) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "evaluation.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    rows = report["questions"]
    with (output / "evaluation.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = list(dict.fromkeys(key for row in rows for key in row if key != "usage"))
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    lines = [
        "# AtlasRAG evaluation",
        "",
        f"- Dataset: `{report['dataset_version']}`",
        f"- Embedding: `{report['embedding_model']}`; generation: `{report['model']}`",
        f"- Cutoff: {report['cutoff']}; {report['case_count']} questions; {report['run_at']}",
        f"- Runner: {report['runtime']['platform']}, Python {report['runtime']['python']}, "
        f"{report['runtime']['logical_cpus']} logical CPUs",
        "",
        "| Mode | Recall | Precision | MRR | nDCG | Hit | Answer success | Abstention |"
        " Citation validity | Search p95 (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, summary in report["baselines"].items():
        fields = (
            "recall",
            "precision",
            "mrr",
            "ndcg",
            "hit_rate",
            "answer_success",
            "unanswerable_abstention",
            "citation_validity",
            "search_p95_ms",
        )
        metrics = ["n/a" if summary[key] is None else f"{summary[key]:.3f}" for key in fields]
        lines.append("| " + " | ".join((mode, *metrics)) + " |")
    lines.extend(("", "## Limitations", "", *[f"- {item}" for item in report["limitations"]]))
    (output / "evaluation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate live AtlasRAG search and citations.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--output", type=Path, default=Path(".data/evaluation"))
    parser.add_argument("--cutoff", type=int, choices=range(1, 26), default=5)
    parser.add_argument("--reranker", action="store_true")
    parser.add_argument("--ingestion-timeout", type=int, default=180)
    parser.add_argument("--request-timeout", type=int, default=40)
    args = parser.parse_args()
    questions = EVAL_ROOT / "questions.jsonl"
    cases = load_cases(questions)
    digest = sha256(questions.read_bytes())
    for source in sorted((EVAL_ROOT / "sample_documents").iterdir()):
        digest.update(source.name.encode())
        digest.update(source.read_bytes())
    with httpx.Client(
        base_url=args.base_url,
        timeout=args.request_timeout,
        trust_env=False,
    ) as client:
        workspace = create_workspace(client, "eval")
        documents = upload_corpus(client, workspace, timeout=args.ingestion_timeout)
        chunks = document_chunks(client, workspace, documents)
        baselines, details, model, embedder = run(
            client, workspace, cases, chunks, args.cutoff, args.reranker
        )
    report = {
        "dataset_version": digest.hexdigest(),
        "model": model,
        "embedding_model": embedder,
        "cutoff": args.cutoff,
        "case_count": len(cases),
        "run_at": datetime.now(UTC).isoformat(),
        "declared_configuration": Settings().model_dump(include=SETTINGS_FIELDS, mode="json"),
        "runtime": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
            "processor": platform.processor(),
        },
        "baselines": baselines,
        "questions": details,
        "limitations": [
            "Small synthetic corpus; metrics do not generalize to production data or other models.",
            "Answer points use case-folded exact matching; semantic entailment is not scored.",
            "Unanswerable cases are excluded from retrieval-size metrics.",
            "Rank ties use chunk UUIDs; ties can resolve differently in re-uploaded workspaces.",
            "Reranker is included only when explicitly enabled and the weights are available.",
        ],
    }
    reports(args.output, report)
    print(f"Wrote JSON, CSV and Markdown reports to {args.output}")


if __name__ == "__main__":
    main()
