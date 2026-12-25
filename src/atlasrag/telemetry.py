import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    fields = (
        "request_id",
        "operation",
        "status",
        "outcome",
        "error_code",
        "duration_ms",
        "exception_type",
        "model",
        "dimensions",
    )

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        payload.update(
            {field: getattr(record, field) for field in self.fields if hasattr(record, field)}
        )
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    logger = logging.getLogger("atlasrag")
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.propagate = False
