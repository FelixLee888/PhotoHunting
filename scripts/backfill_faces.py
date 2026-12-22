#!/usr/bin/env python3
"""Backfill local face detections/embeddings for images that do not have them.

The normal Qwen worker runs face analysis together with image analysis. This
script uses the face-only API endpoint so existing libraries can be filled in
without re-running the (much slower) VLM analysis. Run it with the worker
environment because that is where insightface/onnxruntime are installed:

    .venv-qwen-mlx/bin/python scripts/backfill_faces.py
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from face_analysis import FaceAnalyzer
from florence_worker import DEFAULT_API_BASE_URL, PhotoHuntingApiClient


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base-url", default=DEFAULT_API_BASE_URL)
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--max-items", type=int, default=0, help="0 processes all pending images.")
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument("--request-retries", type=int, default=3)
    parser.add_argument("--retry-delay-seconds", type=float, default=1.0)
    parser.add_argument(
        "--source-path-map",
        action="append",
        default=[],
        metavar="REMOTE=/LOCAL",
        help="Read a mounted local path instead of downloading the image stream. May be repeated.",
    )
    parser.add_argument("--max-edge", type=int, default=2048)
    parser.add_argument("--min-det-score", type=float, default=0.45)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    client = PhotoHuntingApiClient(
        api_base_url=args.api_base_url,
        worker_id="face-backfill",
        analysis_model="face-backfill",
        analysis_version="insightface-buffalo_l",
        timeout_seconds=args.timeout_seconds,
        request_retries=args.request_retries,
        retry_delay_seconds=args.retry_delay_seconds,
        source_path_maps=args.source_path_map,
    )
    analyzer = FaceAnalyzer(
        min_det_score=args.min_det_score,
        max_edge=args.max_edge,
    )
    scanned = 0
    processed = 0
    faces_total = 0
    failures = 0
    after_id: str | None = None
    try:
        while True:
            remaining = args.batch_size
            if args.max_items:
                remaining = min(remaining, args.max_items - scanned)
                if remaining <= 0:
                    break
            jobs = client.list_face_backfill_jobs(limit=max(1, remaining), after_id=after_id)
            if not jobs:
                break
            for job in jobs:
                after_id = str(job["id"])
                scanned += 1
                image = None
                try:
                    image = client.fetch_image(job["stream_url"], job.get("source_path"))
                    faces = analyzer.analyze(image)
                    if not args.dry_run:
                        client.submit_faces(job["id"], faces)
                    processed += 1
                    faces_total += len(faces)
                    logging.info(
                        "faces %s %s faces=%s",
                        "dry" if args.dry_run else "saved",
                        job.get("filename") or job["id"],
                        len(faces),
                    )
                except Exception:
                    failures += 1
                    logging.exception("Face backfill failed for %s (%s)", job.get("filename"), job["id"])
                finally:
                    if image is not None:
                        image.close()
                if args.max_items and scanned >= args.max_items:
                    break
                if args.sleep_seconds > 0:
                    time.sleep(args.sleep_seconds)
            if args.max_items and scanned >= args.max_items:
                break
    finally:
        client.close()
    print(
        f"scanned={scanned} processed={processed} faces={faces_total} failures={failures} dry_run={args.dry_run}",
        flush=True,
    )
    return 0 if failures == 0 or processed > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
