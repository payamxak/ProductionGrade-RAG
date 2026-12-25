# AtlasRAG evaluation

- Dataset: `6925422ac4e4ae5939a96b7cc47fbfd4c840648a1f9d9d52068548fa5da64b3d`
- Embedding: `intfloat/multilingual-e5-small@614241f622f53c4eeff9890bdc4f31cfecc418b3`; generation: `atlasrag/extractive-v1`
- Cutoff: 5; 8 questions; 2026-12-24T13:30:33.364830+00:00
- Runner: Windows-11-10.0.28000-SP0, Python 3.12.16, 8 logical CPUs

| Mode | Recall | Precision | MRR | nDCG | Hit | Answer success | Abstention | Citation validity | Search p95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| lexical | 0.143 | 0.029 | 0.143 | 0.143 | 0.143 | 0.143 | 1.000 | 1.000 | 26.441 |
| vector | 1.000 | 0.257 | 1.000 | 1.000 | 1.000 | 0.714 | 1.000 | 1.000 | 22109.105 |
| hybrid | 1.000 | 0.257 | 1.000 | 1.000 | 1.000 | 0.714 | 1.000 | 1.000 | 115.392 |
| hybrid+reranker | 1.000 | 0.257 | 1.000 | 1.000 | 1.000 | 0.714 | 1.000 | 1.000 | 1762.135 |

## Limitations

- Small synthetic corpus; metrics do not generalize to production data or other models.
- Answer points use case-folded exact matching; semantic entailment is not scored.
- Unanswerable cases are excluded from retrieval-size metrics.
- Rank ties use chunk UUIDs; ties can resolve differently in re-uploaded workspaces.
- Reranker is included only when explicitly enabled and the weights are available.
