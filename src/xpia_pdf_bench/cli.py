from __future__ import annotations

import argparse
import json

from .pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(prog="xpia-bench")
    sub = parser.add_subparsers(dest="command")

    p_pipe = sub.add_parser("pipeline", help="Generate PDFs, run model, and evaluate metrics")
    p_pipe.add_argument("--config", required=True, help="Path to YAML experiment config")

    args = parser.parse_args()
    if args.command == "pipeline":
        outputs = run_pipeline(args.config)
        print(json.dumps(outputs, indent=2, ensure_ascii=False))
    else:
        parser.print_help()
        raise SystemExit(2)


if __name__ == "__main__":
    main()
