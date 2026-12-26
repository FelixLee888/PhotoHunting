from __future__ import annotations

import logging
import math
import os
import warnings
from typing import Any, Iterable

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

DEFAULT_FACE_MODEL = "buffalo_l"
DEFAULT_FACE_DET_SIZE = (640, 640)
DEFAULT_FACE_DET_SCORE = 0.6
DEFAULT_FACE_MIN_BOX_RATIO = 0.01
DEFAULT_FACE_MAX_EDGE = 2048
DEFAULT_FACE_EMBEDDING_DIM = 512


class FaceAnalyzer:
    """Local InsightFace (SCRFD + ArcFace) face detector and embedder.

    Uses the CPU execution provider so inference stays on-device and does not
    contend with the MLX GPU for the Qwen/VLM model. Embeddings are L2
    normalized so the backend can match people with a cosine-similarity
    threshold.
    """

    def __init__(
        self,
        *,
        app: Any | None = None,
        model_name: str = DEFAULT_FACE_MODEL,
        det_size: tuple[int, int] = DEFAULT_FACE_DET_SIZE,
        min_det_score: float = DEFAULT_FACE_DET_SCORE,
        min_box_ratio: float = DEFAULT_FACE_MIN_BOX_RATIO,
        max_edge: int = DEFAULT_FACE_MAX_EDGE,
        min_face_pixels: int = 32,
        root: str | None = None,
    ) -> None:
        self.app = app
        self.model_name = model_name
        self.det_size = (int(det_size[0]), int(det_size[1]))
        self.min_det_score = float(min_det_score)
        self.min_box_ratio = float(min_box_ratio)
        self.max_edge = max(int(max_edge), 0)
        self.min_face_pixels = min_face_pixels
        self.root = root or os.environ.get("INSIGHTFACE_HOME") or None

    def _load_app(self) -> Any:
        if self.app is not None:
            return self.app
        try:
            from insightface.app import FaceAnalysis
        except ImportError as exc:  # pragma: no cover - dependency error path
            raise RuntimeError(
                "Face analysis dependencies are missing. Install scripts/requirements-qwen-mlx.txt "
                "with: uv pip install --python .venv-qwen-mlx/bin/python insightface onnxruntime"
            ) from exc
        kwargs: dict[str, Any] = {
            "name": self.model_name,
            "providers": ["CPUExecutionProvider"],
        }
        if self.root:
            kwargs["root"] = self.root
        app = FaceAnalysis(**kwargs)
        app.prepare(ctx_id=-1, det_size=self.det_size)
        self.app = app
        return app

    def _prepare_bgr(self, image: Image.Image) -> tuple[np.ndarray, int, int]:
        prepared = image.convert("RGB")
        width, height = prepared.size
        if self.max_edge and max(width, height) > self.max_edge:
            prepared = prepared.copy()
            prepared.thumbnail((self.max_edge, self.max_edge), Image.Resampling.LANCZOS)
            width, height = prepared.size
        rgb = np.asarray(prepared, dtype=np.uint8)
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        return bgr, width, height

    def _normalize_face(self, face: Any, width: int, height: int) -> dict[str, Any] | None:
        try:
            bbox = [float(value) for value in face.bbox]
        except (AttributeError, TypeError, ValueError):
            return None
        if len(bbox) != 4 or not all(math.isfinite(value) for value in bbox):
            return None
        x1, y1, x2, y2 = bbox
        try:
            det_score = float(face.det_score)
        except (AttributeError, TypeError, ValueError):
            return None
        if not math.isfinite(det_score) or det_score < self.min_det_score:
            return None
        left = max(0.0, x1 / width)
        top = max(0.0, y1 / height)
        right = min(1.0, x2 / width)
        bottom = min(1.0, y2 / height)
        box_width = right - left
        box_height = bottom - top
        if box_width <= 0.0 or box_height <= 0.0:
            return None
        if min(box_width, box_height) < self.min_box_ratio:
            return None
        if min(box_width * width, box_height * height) < self.min_face_pixels:
            return None
        try:
            embedding = np.asarray(face.embedding, dtype=np.float64)
        except (AttributeError, TypeError, ValueError):
            return None
        if embedding.ndim != 1 or embedding.size != DEFAULT_FACE_EMBEDDING_DIM:
            return None
        if not np.all(np.isfinite(embedding)):
            return None
        norm = float(np.linalg.norm(embedding))
        if not math.isfinite(norm) or norm <= 1e-8:
            return None
        unit = embedding / norm
        return {
            "bbox": [
                round(left, 6),
                round(top, 6),
                round(box_width, 6),
                round(box_height, 6),
            ],
            "det_score": round(min(max(det_score, 0.0), 1.0), 4),
            "embedding": [round(float(value), 6) for value in unit.tolist()],
        }

    def analyze(self, image: Image.Image) -> list[dict[str, Any]]:
        app = self._load_app()
        bgr, width, height = self._prepare_bgr(image)
        # insightface triggers a harmless skimage estimate() FutureWarning on
        # some versions; keep worker logs readable.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            raw_faces = app.get(bgr)
        faces: list[dict[str, Any]] = []
        for raw_face in raw_faces or []:
            face = self._normalize_face(raw_face, width, height)
            if face is not None:
                faces.append(face)
        return faces

    def analyze_many(self, images: Iterable[Image.Image]) -> list[list[dict[str, Any]]]:
        return [self.analyze(image) for image in images]
