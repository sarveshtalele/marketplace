"""Control-plane ASGI entrypoint."""

from marketplace.api.app import app
from marketplace.cli import run_api

__all__ = ["app", "run_api"]

if __name__ == "__main__":
    run_api()
