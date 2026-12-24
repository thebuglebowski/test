"""Application entry point.

Run locally:   python -m app.main          (http://localhost:8000)
Run in Docker: uvicorn app.api_routes:app  (see Dockerfile)
"""
from __future__ import annotations

import uvicorn

from app import config


def main() -> None:
    config.ensure_dirs()
    uvicorn.run("app.api_routes:app", host=config.HOST, port=config.PORT,
                log_level="info", access_log=True)


if __name__ == "__main__":
    main()
