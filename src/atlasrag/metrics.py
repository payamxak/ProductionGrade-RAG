from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("atlasrag_http_requests", "HTTP requests", ["route", "method", "status"])
HTTP_SECONDS = Histogram("atlasrag_http_seconds", "HTTP latency", ["route", "method"])
INGESTION_JOBS = Counter("atlasrag_ingestion_jobs", "Ingestion job outcomes", ["outcome"])
INGESTION_SECONDS = Histogram("atlasrag_ingestion_seconds", "Ingestion attempt latency")
CHUNKS_INDEXED = Counter("atlasrag_chunks_indexed", "Chunks committed to the index")
EMBEDDING_SECONDS = Histogram("atlasrag_embedding_seconds", "Embedding latency", ["operation"])
EMBEDDING_BATCH_SIZE = Histogram(
    "atlasrag_embedding_batch_size",
    "Documents per embedding call",
    buckets=(1, 2, 4, 8, 16, 32, 64),
)
RETRIEVAL_SECONDS = Histogram("atlasrag_retrieval_seconds", "Retrieval latency", ["stage"])
GENERATION_SECONDS = Histogram("atlasrag_generation_seconds", "Provider call latency")
QUERY_OUTCOMES = Counter("atlasrag_query_outcomes", "Query outcomes", ["outcome"])
GENERATION_TOKENS = Counter("atlasrag_generation_tokens", "Reported token usage", ["operation"])
