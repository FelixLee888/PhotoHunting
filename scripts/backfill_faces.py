#!/usr/bin/env python3
"""Backfill local face detections/embeddings for images that do not have them.

The normal Qwen worker runs face analysis together with image analysis. This
script uses the face-only API endpoint without regenerating captions. Qwen
verifies individual face crops locally; pause the normal Qwen worker first.
Run it with the worker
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
from florence_worker import DEFAULT_API_BASE_URL, PhotoHuntingApiClient, register_heif_opener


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
    parser.add_argument("--min-det-score", type=float, default=0.6)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify-human", action="store_true", default=True, help="Use local Qwen crop verification (enabled by default); do not run alongside the main Qwen worker.")
    parser.add_argument("--review-existing", action="store_true", help="Review only images with existing face detections (requires --verify-human).")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if register_heif_opener is not None:
        register_heif_opener()
    if args.review_existing and not args.verify_human:
        raise SystemExit("--review-existing requires --verify-human")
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
    verifier = None
    if args.verify_human:
        from florence_worker import QwenMlxAnalyzer, DEFAULT_QWEN_MODEL_ID
        verifier = QwenMlxAnalyzer(
            model_id=DEFAULT_QWEN_MODEL_ID, model_path=None,
            max_image_edge=2048, analysis_profile="balanced",
        )
        verifier.face_analyzer = analyzer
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
            jobs = client.list_face_backfill_jobs(
                limit=max(1, remaining), after_id=after_id, with_faces=args.review_existing,
            )
            if not jobs:
                break
            for job in jobs:
                after_id = str(job["id"])
                scanned += 1
                image = None
                try:
                    image = client.fetch_image(job["stream_url"], job.get("source_path"))
                    if args.review_existing:
                        original_faces = job["faces_json"]
                        faces = verifier._verify_human_faces(image, original_faces, preserve_uncertain=True)
                    else:
                        faces = verifier._detect_faces(image) if verifier else analyzer.analyze(image)
                    if faces is None:
                        raise RuntimeError("Face verification failed; preserving existing detections.")
                    if not args.dry_run:
                        if args.review_existing:
                            accepted_ids = {face["id"] for face in faces}
                            rejected = [face["id"] for face in original_faces if face["id"] not in accepted_ids]
                            result = client.review_faces(job["id"], rejected) if rejected else {"removed": 0}
                            logging.info("review removed=%d media=%s", result["removed"], job["id"])
                        else:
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
                    if verifier:
                        verifier.vision_cache.clear()
                        verifier.release_memory(collect_python=True, empty_device=True)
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
