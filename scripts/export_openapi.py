"""Write the API description to mobile/src/api/openapi.json, for the phone app's types.

    python -m scripts.export_openapi
    cd mobile && npm run api:types
"""

from __future__ import annotations

import json
from pathlib import Path

from app.api import api

TARGET = Path(__file__).resolve().parent.parent / "mobile" / "src" / "api" / "openapi.json"


def openapi_text() -> str:
    return json.dumps(api.openapi(), indent=1, ensure_ascii=False) + "\n"


def main() -> None:
    TARGET.write_text(openapi_text(), encoding="utf-8")
    print(f"Wrote {TARGET}")


if __name__ == "__main__":
    main()
