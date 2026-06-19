from __future__ import annotations

import argparse

from fb_creotest.web import run_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FB CreoTest local admin.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    run_server(args.host, args.port)


if __name__ == "__main__":
    main()
