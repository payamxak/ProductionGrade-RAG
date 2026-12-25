# Evaluation

The synthetic corpus is in `evals/sample_documents/`, with stable JSONL source labels and expected answer points in `evals/questions.jsonl`. A label is a filename or `filename#section`. The corpus covers exact, paraphrase, multi-chunk, conflicting, unanswerable, adversarial and Persian questions.

```sh
uv run --locked python scripts/run_evaluation.py --output .data/evaluation --cutoff 5
```

Run against a disposable API and worker. The script uploads its own corpus and tests lexical, vector and hybrid on identical questions. Add `--reranker` only when weights are locally available and the server enables it; the runner rejects a reranker baseline if it was not applied. Reports record dataset digest, actual provider identities, declared settings and measurements.

At K, the first matching chunk counts for each relevant source. Recall divides unique hits by labeled sources; precision divides by K; MRR takes the reciprocal of the first hit or zero; nDCG compares discounted binary gain with ideal ranking; hit rate measures whether there was any hit. Retrieval metrics exclude unanswerable cases.

Citation validity checks every returned chunk against the listed generation context and stored document, page/section and quote. Evidence coverage is the fraction of labeled sources cited. Answer success requires all expected points plus valid citations. Abstention requires its explicit flag and no citations. Exact phrase checks cannot evaluate entailment or general production usefulness.

See the [release hash baseline](../evals/results/native-release/evaluation.md), [measured E5/cross-encoder run](../evals/results/native-semantic/evaluation.md) and [load smoke](../evals/results/native-hashing/performance/README.md). Increase `--ingestion-timeout` and `--request-timeout` for a CPU cold start.
