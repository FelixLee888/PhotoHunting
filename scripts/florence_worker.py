#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import gc
import ipaddress
import logging
import socket
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

try:
    from pillow_heif import register_heif_opener
except ImportError:  # pragma: no cover - optional image decoder
    register_heif_opener = None

try:
    import transformers
except ImportError:
    transformers = None

try:
    import torch
    from transformers import AutoModelForCausalLM, AutoProcessor
except ImportError:
    torch = None
    AutoModelForCausalLM = None
    AutoProcessor = None


DEFAULT_API_BASE_URL = "http://felix-ts-230:8000/api"
DEFAULT_MODEL_ID = "microsoft/Florence-2-base-ft"
DEFAULT_QWEN_MODEL_ID = "mlx-community/Qwen3.5-2B-4bit"
DEFAULT_ANALYSIS_VERSION = "florence2-base-ft-v1"
DEFAULT_LIMIT = 2
DEFAULT_POLL_SECONDS = 12
DEFAULT_RETRY_COUNT = 3
DEFAULT_RETRY_DELAY_SECONDS = 5.0
DEFAULT_MAX_IMAGE_EDGE = 2048
DEFAULT_QWEN_MAX_IMAGE_EDGE = 1024
DEFAULT_PREFETCH_NEXT_IMAGE = True
DEFAULT_ANALYSIS_PROFILE = "full"
DEFAULT_TASK_EXECUTION_MODE = "sequential"
TASK_DETAILED_CAPTION = "<DETAILED_CAPTION>"
TASK_MORE_DETAILED_CAPTION = "<MORE_DETAILED_CAPTION>"
TASK_OCR = "<OCR>"
TASK_OBJECT_DETECTION = "<OD>"
ANALYSIS_PROFILES = {"fast", "balanced", "full"}
TASK_EXECUTION_MODES = {"sequential", "batched"}
LANCZOS_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
KEYWORD_STOP_WORDS = {
    "the",
    "and",
    "with",
    "from",
    "into",
    "over",
    "near",
    "while",
    "photo",
    "image",
    "scene",
    "shows",
    "showing",
    "visible",
    "there",
    "this",
    "that",
    "those",
    "these",
    "small",
    "large",
    "group",
    "taken",
    "capture",
    "captured",
    "standing",
    "sitting",
    "close",
    "view",
}
KEYWORD_ALLOWLIST = {
    "animal",
    "autumn",
    "beach",
    "bird",
    "boat",
    "bridge",
    "building",
    "cat",
    "city",
    "cliff",
    "coast",
    "dog",
    "field",
    "flower",
    "forest",
    "garden",
    "harbor",
    "hike",
    "hiking",
    "hill",
    "indoor",
    "island",
    "lake",
    "landscape",
    "market",
    "mountain",
    "museum",
    "night",
    "outdoor",
    "park",
    "path",
    "portrait",
    "ridge",
    "river",
    "road",
    "sailing",
    "sea",
    "shore",
    "sky",
    "snow",
    "street",
    "summit",
    "sunrise",
    "sunset",
    "temple",
    "town",
    "trail",
    "travel",
    "tree",
    "valley",
    "village",
    "water",
    "waterfall",
}
ENVIRONMENT_TAGS = {
    "beach",
    "city",
    "coast",
    "forest",
    "harbor",
    "hiking",
    "indoor",
    "island",
    "lake",
    "landscape",
    "mountain",
    "night",
    "outdoor",
    "ridge",
    "river",
    "sailing",
    "sea",
    "shore",
    "snow",
    "street",
    "sunrise",
    "sunset",
    "trail",
    "travel",
    "valley",
    "water",
}

DATACLASS_KWARGS = {"slots": True} if sys.version_info >= (3, 10) else {}


@dataclass(**DATACLASS_KWARGS)
class AnalysisJob:
    id: str
    filename: str
    source_path: str
    checksum: str
    stream_url: str
    thumbnail_url: str | None
    date_taken: str | None
    width: int | None
    height: int | None
    camera_model: str | None
    country: str | None
    region: str | None
    city: str | None
    place: str | None
    latitude: float | None
    longitude: float | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    analysis_status: str | None = None
    analysis_attempts: int = 0
    analysis_model: str | None = None
    analysis_version: str | None = None


class PhotoHuntingApiClient:
    def __init__(
        self,
        *,
        api_base_url: str,
        worker_id: str,
        analysis_model: str,
        analysis_version: str,
        timeout_seconds: float,
        request_retries: int,
        retry_delay_seconds: float,
        reprocess_completed: bool = True,
        source_path_maps: list[str] | None = None,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.worker_id = worker_id
        self.analysis_model = analysis_model
        self.analysis_version = analysis_version
        self.request_retries = max(request_retries, 1)
        self.retry_delay_seconds = max(retry_delay_seconds, 0.0)
        self.reprocess_completed = reprocess_completed
        self.source_path_maps: list[tuple[Path, Path]] = []
        for source_path_map in source_path_maps or []:
            remote_root, separator, local_root = source_path_map.partition("=")
            if not separator or not remote_root.startswith("/") or not local_root.startswith("/"):
                raise ValueError("--source-path-map must be ABSOLUTE_REMOTE=ABSOLUTE_LOCAL")
            resolved_local_root = Path(local_root).resolve(strict=True)
            if not resolved_local_root.is_dir():
                raise ValueError(f"Local source root is not a directory: {local_root}")
            self.source_path_maps.append((Path(remote_root), resolved_local_root))
        self.api_base_candidates = self._build_api_base_candidates(self.api_base_url)
        self.active_api_base_url = self.api_base_candidates[0]
        self.known_api_hosts = {
            candidate.hostname
            for candidate in self.api_base_candidates
            if candidate.hostname
        }
        self.client = httpx.Client(
            timeout=httpx.Timeout(
                connect=min(timeout_seconds, 10.0),
                read=timeout_seconds,
                write=timeout_seconds,
                pool=timeout_seconds,
            )
        )

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_error: Exception | None = None
        request_urls = self._candidate_request_urls(url)
        total_attempts = self.request_retries * len(request_urls)
        attempt = 0
        for candidate_url in request_urls:
            for _ in range(self.request_retries):
                attempt += 1
                try:
                    response = self.client.request(method, candidate_url, **kwargs)
                    response.raise_for_status()
                    self._remember_successful_base(candidate_url)
                    return response
                except httpx.HTTPStatusError as exc:
                    last_error = exc
                    status_code = exc.response.status_code
                    if not (500 <= status_code < 600):
                        raise
                    if attempt >= total_attempts:
                        break
                    logging.warning(
                        "%s %s failed on attempt %s/%s with HTTP %s",
                        method,
                        candidate_url,
                        attempt,
                        total_attempts,
                        status_code,
                    )
                    time.sleep(self.retry_delay_seconds)
                except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                    last_error = exc
                    if attempt >= total_attempts:
                        break
                    logging.warning(
                        "%s %s failed on attempt %s/%s: %s",
                        method,
                        candidate_url,
                        attempt,
                        total_attempts,
                        exc,
                    )
                    time.sleep(self.retry_delay_seconds)
        assert last_error is not None
        raise last_error

    def list_jobs(self, *, limit: int) -> list[AnalysisJob]:
        response = self._request(
            "GET",
            f"{self.api_base_url}/analysis/jobs",
            params={
                "status": "pending",
                "limit": limit,
                **({"analysis_model": self.analysis_model, "analysis_version": self.analysis_version}
                   if self.reprocess_completed else {}),
            },
        )
        payload = response.json()
        return [self._job_from_payload(job) for job in payload.get("jobs", [])]

    def claim_job(self, media_id: str) -> AnalysisJob:
        response = self._request(
            "POST",
            f"{self.api_base_url}/analysis/jobs/{media_id}/claim",
            json={
                "worker_id": self.worker_id,
                "analysis_model": self.analysis_model,
                "analysis_version": self.analysis_version,
            },
        )
        return self._job_from_payload(response.json())

    def submit_completed(self, media_id: str, payload: dict[str, Any]) -> None:
        self._request(
            "POST",
            f"{self.api_base_url}/analysis/results/{media_id}",
            json={
                "worker_id": self.worker_id,
                "status": "completed",
                "analysis_model": self.analysis_model,
                "analysis_version": self.analysis_version,
                **payload,
            },
        )

    def submit_failed(self, media_id: str, error: str) -> None:
        self._request(
            "POST",
            f"{self.api_base_url}/analysis/results/{media_id}",
            json={
                "worker_id": self.worker_id,
                "status": "failed",
                "analysis_model": self.analysis_model,
                "analysis_version": self.analysis_version,
                "error": error[:1000],
            },
        )

    def heartbeat(self) -> None:
        self._request("POST", f"{self.api_base_url}/analysis/heartbeat/{self.worker_id}")

    def mapped_source_path(self, source_path: str) -> Path | None:
        for remote_root, local_root in self.source_path_maps:
            try:
                relative_path = Path(source_path).relative_to(remote_root)
            except ValueError:
                continue
            local_path = (local_root / relative_path).resolve()
            if not local_path.is_relative_to(local_root):
                raise ValueError(f"Mapped photo escapes the local source root: {source_path}")
            return local_path
        return None

    def fetch_image(self, stream_url: str, source_path: str | None = None) -> Image.Image:
        local_path = self.mapped_source_path(source_path) if source_path else None
        image_bytes = local_path.read_bytes() if local_path else None
        if image_bytes is None:
            image_bytes = self._request("GET", stream_url).content
        try:
            with Image.open(BytesIO(image_bytes)) as image:
                image = ImageOps.exif_transpose(image)
                if image.mode != "RGB":
                    image = image.convert("RGB")
                return image.copy()
        except OSError as exc:
            if "truncated" not in str(exc).lower():
                raise RuntimeError("Unable to fully decode the streamed image.") from exc
            previous_setting = ImageFile.LOAD_TRUNCATED_IMAGES
            try:
                ImageFile.LOAD_TRUNCATED_IMAGES = True
                with Image.open(BytesIO(image_bytes)) as image:
                    image.load()
                    image = ImageOps.exif_transpose(image)
                    if image.mode != "RGB":
                        image = image.convert("RGB")
                    return image.copy()
            except UnidentifiedImageError as fallback_exc:
                raise RuntimeError(
                    "Unable to decode the streamed image. Install pillow-heif for HEIC/HEIF support if needed."
                ) from fallback_exc
            except OSError as fallback_exc:
                raise RuntimeError("Unable to decode the streamed image, even with truncated-image fallback.") from fallback_exc
            finally:
                ImageFile.LOAD_TRUNCATED_IMAGES = previous_setting
        except UnidentifiedImageError as exc:
            raise RuntimeError(
                "Unable to decode the streamed image. Install pillow-heif for HEIC/HEIF support if needed."
            ) from exc

    def close(self) -> None:
        self.client.close()

    def _job_from_payload(self, payload: dict[str, Any]) -> AnalysisJob:
        job_payload = dict(payload)
        stream_url = job_payload.get("stream_url")
        if isinstance(stream_url, str):
            job_payload["stream_url"] = self._normalize_media_url(stream_url)
        thumbnail_url = job_payload.get("thumbnail_url")
        if isinstance(thumbnail_url, str):
            job_payload["thumbnail_url"] = self._normalize_media_url(thumbnail_url)
        return AnalysisJob(**job_payload)

    def _normalize_media_url(self, url: str) -> str:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.hostname or parsed.hostname not in self.known_api_hosts:
            return url
        return self._replace_url_base(url, self.active_api_base_url)

    def _candidate_request_urls(self, url: str) -> list[str]:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.hostname or parsed.hostname not in self.known_api_hosts:
            return [url]
        candidates: list[str] = []
        for base in self._preferred_api_bases():
            candidate_url = self._replace_url_base(url, base)
            if candidate_url not in candidates:
                candidates.append(candidate_url)
        return candidates or [url]

    def _preferred_api_bases(self) -> list[Any]:
        ordered = [self.active_api_base_url]
        for candidate in self.api_base_candidates:
            if candidate.geturl() != self.active_api_base_url.geturl():
                ordered.append(candidate)
        return ordered

    def _remember_successful_base(self, url: str) -> None:
        parsed = urlparse(url)
        for candidate in self.api_base_candidates:
            if parsed.scheme == candidate.scheme and parsed.netloc == candidate.netloc:
                if candidate.geturl() != self.active_api_base_url.geturl():
                    logging.info(
                        "Using responsive API origin %s instead of %s",
                        candidate.geturl(),
                        self.active_api_base_url.geturl(),
                    )
                self.active_api_base_url = candidate
                return

    def _replace_url_base(self, url: str, base: Any) -> str:
        parsed = urlparse(url)
        return urlunparse(
            (
                base.scheme,
                base.netloc,
                parsed.path,
                parsed.params,
                parsed.query,
                parsed.fragment,
            )
        )

    @staticmethod
    def _build_api_base_candidates(api_base_url: str) -> list[Any]:
        parsed = urlparse(api_base_url)
        candidates = [parsed]
        hostname = parsed.hostname
        if not hostname or PhotoHuntingApiClient._is_ip_address(hostname):
            return candidates
        try:
            resolved_ip = socket.gethostbyname(hostname)
        except OSError:
            return candidates
        if not resolved_ip or resolved_ip == hostname:
            return candidates
        ip_netloc = resolved_ip
        if parsed.port:
            ip_netloc = f"{resolved_ip}:{parsed.port}"
        ip_candidate = parsed._replace(netloc=ip_netloc)
        candidates.append(ip_candidate)
        return candidates

    @staticmethod
    def _is_ip_address(value: str) -> bool:
        try:
            ipaddress.ip_address(value)
            return True
        except ValueError:
            return False


class FlorenceAnalyzer:
    def __init__(
        self,
        *,
        model_id: str,
        device: str,
        max_image_edge: int,
        analysis_profile: str,
        task_execution_mode: str,
    ) -> None:
        self.model_id = model_id
        self.device = device
        self.max_image_edge = max(max_image_edge, 0)
        self.analysis_profile = analysis_profile if analysis_profile in ANALYSIS_PROFILES else DEFAULT_ANALYSIS_PROFILE
        self.task_execution_mode = (
            task_execution_mode if task_execution_mode in TASK_EXECUTION_MODES else DEFAULT_TASK_EXECUTION_MODE
        )
        self.torch_dtype = torch.float16 if device in {"cuda", "mps"} else torch.float32
        self.processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True)
        self.model = AutoModelForCausalLM.from_pretrained(
            model_id,
            trust_remote_code=True,
            attn_implementation="eager",
            torch_dtype=self.torch_dtype,
        ).to(device)
        self.model.eval()
        self.generation_config = copy.deepcopy(self.model.generation_config)
        self.generation_config.num_beams = 1
        self.generation_config.early_stopping = False
        self.generation_config._from_model_config = False
        tasks = [TASK_MORE_DETAILED_CAPTION]
        if self.analysis_profile in {"balanced", "full"}:
            tasks.append(TASK_DETAILED_CAPTION)
        if self.analysis_profile == "full":
            tasks.extend([TASK_OCR, TASK_OBJECT_DETECTION])
        self.task_text_inputs = {
            task: self._prepare_text_inputs(task)
            for task in tasks
        }

    def analyze(self, job: AnalysisJob, image: Image.Image) -> dict[str, Any]:
        started_at = time.perf_counter()
        prepared_image = self._prepare_image(image)
        pixel_values = None
        try:
            pixel_values = self._prepare_pixel_values(prepared_image)
            image_size = (prepared_image.width, prepared_image.height)

            task_payloads = self._run_profile_tasks(image_size, pixel_values)
            caption_dense = self._text_from_payload(task_payloads.get(TASK_MORE_DETAILED_CAPTION))
            caption_ai = self._text_from_payload(task_payloads.get(TASK_DETAILED_CAPTION))
            ocr_text = clean_text(" ".join(strings_from_payload(task_payloads.get(TASK_OCR)).split()))
            objects = self._objects_from_payload(task_payloads.get(TASK_OBJECT_DETECTION))
            tags = build_tag_list(caption_ai, caption_dense, ocr_text, objects)
            landmarks = infer_landmarks(job, caption_ai, caption_dense, ocr_text)
            scene_tags = [tag for tag in tags if tag in ENVIRONMENT_TAGS]

            scene_json: dict[str, Any] = {
                "summary": caption_dense or caption_ai,
                "environment_tags": scene_tags,
                "source": self.model_id,
                "analysis_profile": self.analysis_profile,
            }
            if landmarks:
                scene_json["place_hint"] = landmarks[0]
            elif job.place:
                scene_json["place_hint"] = job.place
            elif job.city:
                scene_json["place_hint"] = job.city

            return {
                "caption_ai": caption_ai,
                "caption_dense": caption_dense,
                "ocr_text": ocr_text,
                "objects_json": objects,
                "tags_json": tags,
                "landmarks_json": landmarks,
                "scene_json": scene_json,
            }
        finally:
            logging.info(
                "Analysis profile %s completed for %s in %.1fs",
                self.analysis_profile,
                job.filename,
                time.perf_counter() - started_at,
            )
            del pixel_values
            if prepared_image is not image:
                prepared_image.close()
            self.release_memory(collect_python=True, empty_device=True)

    def _text_task(self, image_size: tuple[int, int], pixel_values, task: str, *, max_new_tokens: int) -> str | None:
        payload = self._run_task(image_size, pixel_values, task, max_new_tokens=max_new_tokens)
        return self._text_from_payload(payload)

    def _ocr_task(self, image_size: tuple[int, int], pixel_values) -> str | None:
        payload = self._run_task(image_size, pixel_values, task=TASK_OCR, max_new_tokens=192)
        return clean_text(" ".join(strings_from_payload(payload).split()))

    def _object_detection_task(self, image_size: tuple[int, int], pixel_values) -> list[str]:
        payload = self._run_task(image_size, pixel_values, task=TASK_OBJECT_DETECTION, max_new_tokens=256)
        return self._objects_from_payload(payload)

    def _run_profile_tasks(self, image_size: tuple[int, int], pixel_values) -> dict[str, Any]:
        task_token_limits = {
            TASK_MORE_DETAILED_CAPTION: 160,
        }
        if self.analysis_profile in {"balanced", "full"}:
            task_token_limits[TASK_DETAILED_CAPTION] = 96
        if self.analysis_profile == "full":
            task_token_limits[TASK_OCR] = 192
            task_token_limits[TASK_OBJECT_DETECTION] = 256

        if self.task_execution_mode == "batched" and len(task_token_limits) > 1:
            return self._run_tasks_batched(image_size, pixel_values, task_token_limits)
        return {
            task: self._run_task(image_size, pixel_values, task, max_new_tokens=max_new_tokens)
            for task, max_new_tokens in task_token_limits.items()
        }

    @staticmethod
    def _text_from_payload(payload: Any) -> str | None:
        return clean_text(strings_from_payload(payload))

    @staticmethod
    def _objects_from_payload(payload: Any) -> list[str]:
        task_payload = extract_task_payload(payload, TASK_OBJECT_DETECTION)
        if isinstance(task_payload, dict):
            labels = task_payload.get("labels") or []
            return normalize_list(labels)
        return normalize_list(flatten_strings(task_payload))

    def _run_task(self, image_size: tuple[int, int], pixel_values, task: str, *, max_new_tokens: int) -> Any:
        generated_ids = None
        generated_ids_cpu = None
        generated_text = None
        try:
            text_inputs = self.task_text_inputs.get(task)
            if text_inputs is None:
                text_inputs = self._prepare_text_inputs(task)
                self.task_text_inputs[task] = text_inputs

            with torch.inference_mode():
                generated_ids = self.model.generate(
                    input_ids=text_inputs.get("input_ids"),
                    pixel_values=pixel_values,
                    attention_mask=text_inputs.get("attention_mask"),
                    generation_config=self.generation_config,
                    max_new_tokens=max_new_tokens,
                    do_sample=False,
                    use_cache=False,
                )

            generated_ids_cpu = generated_ids.detach().to("cpu")
            generated_text = self.processor.batch_decode(generated_ids_cpu, skip_special_tokens=False)[0]
            return self.processor.post_process_generation(
                generated_text,
                task=task,
                image_size=image_size,
            )
        finally:
            del generated_text
            del generated_ids_cpu
            del generated_ids

    def _run_tasks_batched(
        self,
        image_size: tuple[int, int],
        pixel_values,
        task_token_limits: dict[str, int],
    ) -> dict[str, Any]:
        tasks = list(task_token_limits)
        generated_ids = None
        generated_ids_cpu = None
        generated_texts: list[str] | None = None
        batch_pixel_values = None
        try:
            text_inputs = self._prepare_text_inputs_for_tasks(tasks)
            batch_pixel_values = pixel_values.repeat(len(tasks), 1, 1, 1)
            with torch.inference_mode():
                generated_ids = self.model.generate(
                    input_ids=text_inputs.get("input_ids"),
                    pixel_values=batch_pixel_values,
                    generation_config=self.generation_config,
                    max_new_tokens=max(task_token_limits.values()),
                    do_sample=False,
                    use_cache=False,
                )

            generated_ids_cpu = generated_ids.detach().to("cpu")
            generated_texts = self.processor.batch_decode(generated_ids_cpu, skip_special_tokens=False)
            return {
                task: self.processor.post_process_generation(
                    generated_text,
                    task=task,
                    image_size=image_size,
                )
                for task, generated_text in zip(tasks, generated_texts, strict=False)
            }
        finally:
            del generated_texts
            del generated_ids_cpu
            del generated_ids
            del batch_pixel_values

    def _prepare_text_inputs(self, task: str) -> dict[str, Any]:
        return self._prepare_text_inputs_for_tasks([task])

    def _prepare_text_inputs_for_tasks(self, tasks: list[str]) -> dict[str, Any]:
        prompts = self.processor._construct_prompts(tasks)
        inputs = self.processor.tokenizer(
            prompts,
            return_tensors="pt",
            return_token_type_ids=False,
            padding=True,
        )
        prepared_inputs: dict[str, Any] = {}
        for key, value in inputs.items():
            prepared_inputs[key] = value.to(self.device)
        return prepared_inputs

    def _prepare_pixel_values(self, image: Image.Image):
        image_inputs = self.processor.image_processor(image, return_tensors="pt")
        pixel_values = image_inputs.get("pixel_values")
        if pixel_values is None:
            raise RuntimeError("Florence image processor did not return pixel values.")
        return pixel_values.to(self.device).to(self.torch_dtype)

    def release_memory(self, *, collect_python: bool = False, empty_device: bool = False) -> None:
        if collect_python:
            gc.collect()
        if not empty_device:
            return
        if self.device == "cuda" and torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif self.device == "mps" and hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
            try:
                torch.mps.empty_cache()
            except RuntimeError:
                pass

    def _prepare_image(self, image: Image.Image) -> Image.Image:
        if self.max_image_edge <= 0:
            return image
        longest_edge = max(image.width, image.height)
        if longest_edge <= self.max_image_edge:
            return image
        resized = image.copy()
        resized.thumbnail((self.max_image_edge, self.max_image_edge), LANCZOS_RESAMPLE)
        logging.info(
            "Downscaled %s from %sx%s to %sx%s for Florence analysis",
            getattr(image, "filename", "image"),
            image.width,
            image.height,
            resized.width,
            resized.height,
        )
        return resized


class QwenMlxAnalyzer:
    CAPTION_PROMPT = (
        "Describe this travel image in two factual sentences. Mention the main subjects, "
        "activity, and setting. Include only details visible in the image; do not guess "
        "a country or city unless a distinctive landmark or readable text supports it."
    )
    OCR_PROMPT = "Transcribe only clearly readable text in this image. If none is visible, reply NONE."

    def __init__(self, *, model_id: str, model_path: str | None, max_image_edge: int, analysis_profile: str) -> None:
        if sys.platform != "darwin":
            raise SystemExit("The Qwen MLX engine requires an Apple Silicon Mac.")
        try:
            from mlx_vlm import generate, load
            from mlx_vlm.prompt_utils import apply_chat_template
            from mlx_vlm.utils import load_config
        except ImportError as exc:
            raise SystemExit("Qwen MLX dependencies are missing. Install mlx-vlm in a separate Python environment.") from exc

        self.model_id = model_id
        self.max_image_edge = max(max_image_edge, 0)
        self.analysis_profile = analysis_profile
        self.generate = generate
        self.apply_chat_template = apply_chat_template
        model_source = model_path or model_id
        self.model, self.processor = load(model_source)
        self.config = load_config(model_source)

    def analyze(self, job: AnalysisJob, image: Image.Image) -> dict[str, Any]:
        started_at = time.perf_counter()
        prepared_image = image.copy()
        try:
            if self.max_image_edge and max(prepared_image.size) > self.max_image_edge:
                prepared_image.thumbnail((self.max_image_edge, self.max_image_edge), LANCZOS_RESAMPLE)
            with tempfile.TemporaryDirectory(prefix="photohunting-qwen-") as directory:
                image_path = Path(directory) / "image.jpg"
                prepared_image.save(image_path, format="JPEG", quality=88)
                caption = self._ask(self.CAPTION_PROMPT, image_path, max_tokens=128)
                if not caption:
                    raise RuntimeError("Qwen returned an empty image caption.")
                ocr_text = None
                if self.analysis_profile == "full":
                    ocr_text = self._ask(self.OCR_PROMPT, image_path, max_tokens=96)
                    if ocr_text and ocr_text.upper().strip(" .") == "NONE":
                        ocr_text = None

            tags = build_tag_list(caption, caption, ocr_text, [])
            landmarks = infer_landmarks(job, caption, ocr_text)
            scene_json: dict[str, Any] = {
                "summary": caption,
                "environment_tags": [tag for tag in tags if tag in ENVIRONMENT_TAGS],
                "source": self.model_id,
                "analysis_profile": self.analysis_profile,
            }
            if landmarks:
                scene_json["place_hint"] = landmarks[0]
            elif job.place or job.city:
                scene_json["place_hint"] = job.place or job.city
            return {
                "caption_ai": caption,
                "caption_dense": caption,
                "ocr_text": ocr_text,
                "objects_json": [],
                "tags_json": tags,
                "landmarks_json": landmarks,
                "scene_json": scene_json,
            }
        finally:
            prepared_image.close()
            logging.info("Qwen profile %s completed for %s in %.1fs", self.analysis_profile, job.filename, time.perf_counter() - started_at)

    def _ask(self, question: str, image_path: Path, *, max_tokens: int) -> str | None:
        prompt = self.apply_chat_template(self.processor, self.config, question, num_images=1)
        result = self.generate(
            self.model,
            self.processor,
            prompt,
            image=str(image_path),
            max_tokens=max_tokens,
            temperature=0.0,
            verbose=False,
        )
        return clean_text(result.text)


def extract_task_payload(payload: Any, task: str) -> Any:
    if isinstance(payload, dict):
        if task in payload:
            return payload[task]
        if len(payload) == 1:
            return next(iter(payload.values()))
    return payload


def flatten_strings(payload: Any) -> list[str]:
    if isinstance(payload, str):
        cleaned = clean_text(payload)
        return [cleaned] if cleaned else []
    if isinstance(payload, dict):
        strings: list[str] = []
        for key, value in payload.items():
            if key in {"bboxes", "quad_boxes", "polygons"}:
                continue
            strings.extend(flatten_strings(value))
        return strings
    if isinstance(payload, list):
        strings: list[str] = []
        for value in payload:
            strings.extend(flatten_strings(value))
        return strings
    return []


def strings_from_payload(payload: Any) -> str:
    task_payload = payload
    if isinstance(payload, dict) and len(payload) == 1:
        task_payload = next(iter(payload.values()))
    return " ".join(flatten_strings(task_payload))


def clean_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def normalize_list(values: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    normalized: list[str] = []
    for value in values or []:
        if not isinstance(value, str):
            continue
        cleaned = value.strip().lower()
        if cleaned and cleaned not in normalized:
            normalized.append(cleaned)
    return normalized


def build_tag_list(caption_ai: str | None, caption_dense: str | None, ocr_text: str | None, objects: list[str]) -> list[str]:
    counts: Counter[str] = Counter()
    for value in [caption_ai or "", caption_dense or "", ocr_text or ""]:
        for raw_token in value.lower().replace("/", " ").split():
            token = "".join(character for character in raw_token if character.isalnum() or character == "-").strip("-")
            if len(token) < 3 or token in KEYWORD_STOP_WORDS:
                continue
            if token in KEYWORD_ALLOWLIST:
                counts[token] += 2
    for item in objects:
        if item:
            counts[item.lower()] += 3

    ordered = [token for token, _ in counts.most_common()]
    return ordered[:12]


def infer_landmarks(job: AnalysisJob, *texts: str | None) -> list[str]:
    combined = " ".join(text for text in texts if text).lower()
    candidates = [job.place, job.city, job.region, job.country]
    matches: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        normalized = candidate.strip().lower()
        if normalized and normalized in combined and normalized not in matches:
            matches.append(normalized)
    return matches[:4]


def describe_accelerators() -> str:
    mps_built = bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_built())
    mps_available = bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
    return (
        f"cuda_available={torch.cuda.is_available()}, "
        f"mps_built={mps_built}, "
        f"mps_available={mps_available}"
    )


def resolve_device(requested: str, *, require_accelerator: bool = False) -> str:
    if requested != "auto":
        if requested == "mps" and not (getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()):
            raise SystemExit(f"MPS was requested but is not available ({describe_accelerators()}).")
        if requested == "cuda" and not torch.cuda.is_available():
            raise SystemExit(f"CUDA was requested but is not available ({describe_accelerators()}).")
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    if require_accelerator:
        raise SystemExit(f"No hardware accelerator is available for --device auto ({describe_accelerators()}).")
    logging.warning("No hardware accelerator is available for --device auto; using CPU (%s).", describe_accelerators())
    return "cpu"


def build_worker_id() -> str:
    return f"{socket.gethostname()}-florence"


def derive_analysis_version(model_id: str, profile: str) -> str:
    model_name = model_id.rsplit("/", maxsplit=1)[-1].lower().replace("_", "-")
    if profile == DEFAULT_ANALYSIS_PROFILE:
        return f"{model_name}-v1"
    return f"{model_name}-{profile}-v1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the PhotoHunting image analysis worker.")
    parser.add_argument("--api-base-url", default=DEFAULT_API_BASE_URL)
    parser.add_argument("--worker-id", default=build_worker_id())
    parser.add_argument("--engine", choices=["florence", "qwen-mlx"], default="florence")
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--model-path", help="Optional local model directory for the Qwen MLX engine.")
    parser.add_argument("--source-path-map", action="append", help="Map a NAS photo root to a local mount: ABSOLUTE_REMOTE=ABSOLUTE_LOCAL. Repeat for each share.")
    parser.add_argument("--local-sources-only", action="store_true", help="Claim only jobs whose photos are readable on a mapped local mount.")
    parser.add_argument("--analysis-version", default=DEFAULT_ANALYSIS_VERSION)
    parser.add_argument("--device", choices=["auto", "cpu", "mps", "cuda"], default="auto")
    parser.add_argument(
        "--require-accelerator",
        action="store_true",
        help="Fail instead of silently using CPU when --device auto cannot find CUDA or MPS.",
    )
    parser.add_argument(
        "--analysis-profile",
        choices=sorted(ANALYSIS_PROFILES),
        default=None,
        help="Florence defaults to full; Qwen defaults to balanced (one caption). Qwen full adds OCR.",
    )
    parser.add_argument(
        "--task-execution-mode",
        choices=sorted(TASK_EXECUTION_MODES),
        default=DEFAULT_TASK_EXECUTION_MODE,
        help="sequential runs one Florence task at a time; batched sends profile tasks in one generate call.",
    )
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--poll-seconds", type=float, default=DEFAULT_POLL_SECONDS)
    parser.add_argument("--timeout-seconds", type=float, default=240.0)
    parser.add_argument("--request-retries", type=int, default=DEFAULT_RETRY_COUNT)
    parser.add_argument("--retry-delay-seconds", type=float, default=DEFAULT_RETRY_DELAY_SECONDS)
    parser.add_argument("--max-image-edge", type=int, default=None)
    parser.add_argument(
        "--reprocess-completed",
        action="store_true",
        help="Allow a new model/version to re-analyze completed photos. Qwen defaults to pending/failed only.",
    )
    parser.add_argument(
        "--prefetch-next-image",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_PREFETCH_NEXT_IMAGE,
        help="Fetch and decode the next claimed image in a background thread while Florence analyzes the current image.",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Analyze pending jobs without claiming or submitting results, and print timing metrics.",
    )
    parser.add_argument("--benchmark-limit", type=int, default=1)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def run_benchmark(args: argparse.Namespace, client: PhotoHuntingApiClient, analyzer: FlorenceAnalyzer | QwenMlxAnalyzer) -> int:
    limit = max(args.benchmark_limit, 1)
    logging.info(
        "Benchmarking model=%s profile=%s device=%s max_image_edge=%s limit=%s",
        args.model_id,
        args.analysis_profile,
        analyzer.device,
        args.max_image_edge,
        limit,
    )
    try:
        jobs = client.list_jobs(limit=limit)
    except httpx.HTTPError as exc:
        logging.warning("Benchmark queue fetch failed: %s", exc)
        return 1
    if not jobs:
        logging.info("No pending jobs available for benchmark.")
        return 0

    timings: list[float] = []
    for job in jobs[:limit]:
        image: Image.Image | None = None
        started_at = time.perf_counter()
        try:
            image = client.fetch_image(job.stream_url, job.source_path)
            analyzer.analyze(job, image)
            elapsed = time.perf_counter() - started_at
            timings.append(elapsed)
            logging.info("BENCHMARK %.1fs %s", elapsed, job.filename)
        except Exception:
            logging.exception("Benchmark failed for %s", job.filename)
        finally:
            if image is not None:
                image.close()

    if timings:
        total = sum(timings)
        logging.info(
            "BENCHMARK SUMMARY count=%s total=%.1fs avg=%.1fs min=%.1fs max=%.1fs",
            len(timings),
            total,
            total / len(timings),
            min(timings),
            max(timings),
        )
    return 0 if timings else 1


def run_worker(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logging.getLogger("transformers.generation.configuration_utils").setLevel(logging.ERROR)
    logging.getLogger("transformers.generation.utils").setLevel(logging.ERROR)

    if args.engine == "qwen-mlx":
        if args.device not in {"auto", "mps"}:
            raise SystemExit("Qwen MLX runs on Apple GPU; use --device auto or --device mps.")
        if args.model_id == DEFAULT_MODEL_ID:
            args.model_id = DEFAULT_QWEN_MODEL_ID
        if args.worker_id == build_worker_id():
            args.worker_id = f"{socket.gethostname()}-qwen-mlx"
        args.analysis_profile = args.analysis_profile or "balanced"
        args.max_image_edge = DEFAULT_QWEN_MAX_IMAGE_EDGE if args.max_image_edge is None else args.max_image_edge
        device = "mps"
        logging.info("Loading Qwen MLX model %s on Apple GPU", args.model_path or args.model_id)
        analyzer = QwenMlxAnalyzer(
            model_id=args.model_id,
            model_path=args.model_path,
            max_image_edge=args.max_image_edge,
            analysis_profile=args.analysis_profile,
        )
    else:
        if torch is None or transformers is None or AutoProcessor is None:
            raise SystemExit("Missing Florence dependencies. Install scripts/requirements-florence.txt first.")
        major_version = int(transformers.__version__.split(".", maxsplit=1)[0])
        if major_version >= 5:
            raise SystemExit(
                "Florence-2 currently needs transformers 4.x in this worker setup. "
                f"Found transformers {transformers.__version__}. "
                "Run: pip install --upgrade --force-reinstall "
                "\"transformers>=4.49,<5\" \"tokenizers<0.22\""
            )
        args.analysis_profile = args.analysis_profile or DEFAULT_ANALYSIS_PROFILE
        args.max_image_edge = DEFAULT_MAX_IMAGE_EDGE if args.max_image_edge is None else args.max_image_edge
        device = resolve_device(args.device, require_accelerator=args.require_accelerator)
        logging.info("Loading Florence model %s on %s (%s)", args.model_id, device, describe_accelerators())
        analyzer = FlorenceAnalyzer(
            model_id=args.model_id,
            device=device,
            max_image_edge=args.max_image_edge,
            analysis_profile=args.analysis_profile,
            task_execution_mode=args.task_execution_mode,
        )
    if register_heif_opener is not None:
        register_heif_opener()
    if args.analysis_version == DEFAULT_ANALYSIS_VERSION:
        args.analysis_version = derive_analysis_version(args.model_id, args.analysis_profile)
    client = PhotoHuntingApiClient(
        api_base_url=args.api_base_url,
        worker_id=args.worker_id,
        analysis_model=args.model_id,
        analysis_version=args.analysis_version,
        timeout_seconds=args.timeout_seconds,
        request_retries=args.request_retries,
        retry_delay_seconds=args.retry_delay_seconds,
        reprocess_completed=args.engine == "florence" or args.reprocess_completed,
        source_path_maps=args.source_path_map,
    )
    if args.local_sources_only and not client.source_path_maps:
        raise SystemExit("--local-sources-only requires at least one --source-path-map")

    try:
        if args.benchmark:
            return run_benchmark(args, client, analyzer)
        idle_polls = 0
        while True:
            try:
                # Skip heartbeat when idle — it is a SQLite write on the server
                # and only matters while a claim is held. Heartbeat after each
                # claim/submit covers the active case.
                jobs = client.list_jobs(limit=max(args.limit, 20) if args.local_sources_only else args.limit)
                if args.local_sources_only:
                    jobs = [job for job in jobs if (path := client.mapped_source_path(job.source_path)) and path.is_file()][:args.limit]
            except httpx.HTTPError as exc:
                logging.warning("Queue check failed: %s", exc)
                if args.once:
                    return 1
                time.sleep(args.poll_seconds)
                continue
            if not jobs:
                idle_polls += 1
                logging.info("No analysis jobs available (idle poll %s).", idle_polls)
                if args.once:
                    return 0
                # Back off gradually when idle to reduce server load.
                time.sleep(min(args.poll_seconds * 2, 60.0) if idle_polls >= 3 else args.poll_seconds)
                continue
            idle_polls = 0

            claimed_any = False
            claimed_jobs: list[AnalysisJob] = []
            for job in jobs:
                try:
                    claimed_job = client.claim_job(job.id)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in {409, 500, 503}:
                        logging.warning("Claim skipped for %s: %s", job.id, exc)
                        continue
                    raise
                except httpx.HTTPError as exc:
                    logging.warning("Claim failed for %s: %s", job.id, exc)
                    continue

                claimed_any = True
                claimed_jobs.append(claimed_job)

            if not claimed_jobs:
                if args.once:
                    return 0
                if not claimed_any:
                    time.sleep(args.poll_seconds)
                continue

            fetch_executor = ThreadPoolExecutor(max_workers=1) if args.prefetch_next_image and len(claimed_jobs) > 1 else None
            prefetched_future: Future[Image.Image] | None = None
            prefetched_job_id: str | None = None

            def schedule_prefetch(next_index: int) -> None:
                nonlocal prefetched_future, prefetched_job_id
                if fetch_executor is None or next_index >= len(claimed_jobs):
                    return
                next_job = claimed_jobs[next_index]
                if prefetched_future is not None and prefetched_job_id == next_job.id:
                    return
                prefetched_future = fetch_executor.submit(client.fetch_image, next_job.stream_url, next_job.source_path)
                prefetched_job_id = next_job.id

            try:
                for index, claimed_job in enumerate(claimed_jobs):
                    logging.info("Analyzing %s", claimed_job.source_path)
                    image: Image.Image | None = None
                    try:
                        if prefetched_future is not None and prefetched_job_id == claimed_job.id:
                            current_future = prefetched_future
                            prefetched_future = None
                            prefetched_job_id = None
                            image = current_future.result()
                        else:
                            image = client.fetch_image(claimed_job.stream_url, claimed_job.source_path)

                        schedule_prefetch(index + 1)
                        payload = analyzer.analyze(claimed_job, image)
                    except Exception as exc:  # pragma: no cover - worker runtime path
                        message = str(exc) or exc.__class__.__name__
                        logging.exception("Failed to analyze %s", claimed_job.filename)
                        try:
                            client.submit_failed(claimed_job.id, message)
                        except httpx.HTTPError as submit_exc:
                            logging.warning("Unable to submit failure for %s: %s", claimed_job.id, submit_exc)
                        continue

                    try:
                        client.submit_completed(claimed_job.id, payload)
                        logging.info("Completed %s", claimed_job.filename)
                    except httpx.HTTPError as exc:
                        logging.warning(
                            "Completion submit state unknown for %s after API error: %s. "
                            "Leaving the claim for retry instead of marking analysis failed.",
                            claimed_job.id,
                            exc,
                        )
                    except Exception:
                        logging.exception(
                            "Unexpected completion submit error for %s. "
                            "Leaving the claim for retry instead of marking analysis failed.",
                            claimed_job.id,
                        )
                    finally:
                        if image is not None:
                            image.close()
                        try:
                            client.heartbeat()
                        except httpx.HTTPError as exc:
                            logging.warning("Final heartbeat failed: %s", exc)
            finally:
                if prefetched_future is not None and prefetched_future.done():
                    try:
                        prefetched_image = prefetched_future.result()
                    except Exception:
                        prefetched_image = None
                    if prefetched_image is not None:
                        prefetched_image.close()
                if fetch_executor is not None:
                    fetch_executor.shutdown(wait=False, cancel_futures=True)

            if args.once:
                return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(run_worker(parse_args()))
