import argparse
import sys
from datetime import date
from pathlib import Path

from .generator import generate_inputs
from .pipeline import reconcile_batch


def _parse_batch_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a valid calendar date in YYYY-MM-DD format")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a synthetic payment reconciliation batch.")
    parser.add_argument(
        "--batch-date",
        type=_parse_batch_date,
        default=date.today(),
        help="Batch date in YYYY-MM-DD format (default: computer's local date).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Root folder for batch inputs and outputs (default: ./data).",
    )
    parser.add_argument(
        "--reconcile-only",
        action="store_true",
        help="Read existing synthetic CSVs without regenerating them.",
    )
    args = parser.parse_args(argv)

    raw_dir = args.data_dir / "raw" / args.batch_date.isoformat()
    output_dir = args.data_dir / "output" / args.batch_date.isoformat()
    try:
        if not args.reconcile_only:
            generate_inputs(raw_dir, args.batch_date)
        report = reconcile_batch(raw_dir, output_dir, args.batch_date)
    except (OSError, ValueError) as error:
        print(f"Batch failed: {error}", file=sys.stderr)
        return 1

    print(
        f"Batch {report['batch_id']}: {report['matched_count']} matched, "
        f"{report['exception_count']} exceptions, {report['quarantined_count']} quarantined."
    )
    print(f"Report: {output_dir / 'report.json'}")
    return 0

