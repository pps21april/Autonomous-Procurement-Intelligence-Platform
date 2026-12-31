"""Verify LangSmith observability configuration without printing any secrets.

Usage:
    uv run python -m scripts.verify_langsmith
"""

import json
import sys

from app.core.config import get_settings
from app.core.observability import get_langsmith_status


def main() -> int:
    settings = get_settings()
    status = get_langsmith_status()
    payload = {
        "app_name": settings.app_name,
        "app_env": settings.app_env,
        "gemini_model": settings.gemini_model,
        "gemini_api_key_configured": bool(
            settings.gemini_api_key and not settings.gemini_api_key.startswith("your_")
        ),
        "langsmith": status.to_dict(),
    }
    print(json.dumps(payload, indent=2))
    if not status.ready_to_trace:
        print(
            "\nTo enable LangSmith tracing, add these lines to your .env:\n"
            "  LANGCHAIN_TRACING_V2=true\n"
            "  LANGSMITH_API_KEY=<your-langsmith-api-key>\n"
            "  LANGSMITH_PROJECT=procure-ai\n",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
