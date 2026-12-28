"""Standalone launcher for the Coordination Sidecar + Web Demo Dashboard."""

from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Run oneM2M Semantic Coordinator & Demo Dashboard")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port (default: 8000, or 8501)")
    args = parser.parse_args()
    print(f"Sidecar API:        http://{args.host}:{args.port}/api/v1/coordinate")
    print(f"Web Demo Dashboard: http://{args.host}:{args.port}/ui")
    uvicorn.run("coordinator.api:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
