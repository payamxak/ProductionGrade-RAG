import argparse

from atlasrag.config import Settings

SAFE_FILES = ["*.json", "*.model", "model.safetensors", "vocab.txt", "merges.txt"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Explicitly cache pinned AtlasRAG model weights.")
    parser.add_argument("--reranker", action="store_true")
    args = parser.parse_args()
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        parser.error("Install the model extra with uv sync --extra models")
    settings = Settings()
    models = [(settings.embedding_model_id, settings.embedding_revision)]
    if args.reranker:
        models.append((settings.reranker_model_id, settings.reranker_revision))
    for model, revision in models:
        snapshot_download(repo_id=model, revision=revision, allow_patterns=SAFE_FILES)
        print(f"Cached {model} at {revision}")


if __name__ == "__main__":
    main()
