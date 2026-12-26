import math
import unittest
from pathlib import Path
import sys

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from face_analysis import FaceAnalyzer  # noqa: E402


class FakeFace:
    def __init__(self, bbox, det_score, embedding):
        self.bbox = bbox
        self.det_score = det_score
        self.embedding = embedding


class FakeApp:
    def __init__(self, faces):
        self.faces = faces
        self.seen = []

    def get(self, image):
        self.seen.append(image)
        return self.faces


class FaceAnalyzerTests(unittest.TestCase):
    def test_normalizes_bbox_and_embedding_and_filters_noise(self):
        faces = [
            FakeFace([20.0, 10.0, 60.0, 90.0], 0.92, [3.0] + [0.0] * 511),
            FakeFace([0.0, 0.0, 1.0, 1.0], 0.95, [1.0] + [0.0] * 511),
            FakeFace([0.0, 0.0, 50.0, 50.0], 0.1, [1.0] + [0.0] * 511),
            FakeFace([0.0, 0.0, 50.0, 50.0], 0.9, [0.0] * 511),
            FakeFace([0.0, 0.0, 50.0, 50.0], 0.9, [1.0, 2.0]),
        ]
        app = FakeApp(faces)
        analyzer = FaceAnalyzer(app=app, min_det_score=0.45, min_box_ratio=0.01)
        image = Image.new("RGB", (200, 100), "white")
        result = analyzer.analyze(image)
        self.assertEqual(len(app.seen), 1)
        self.assertEqual(len(result), 1)
        face = result[0]
        self.assertEqual(face["bbox"], [0.1, 0.1, 0.2, 0.8])
        self.assertEqual(face["det_score"], 0.92)
        self.assertAlmostEqual(sum(value * value for value in face["embedding"]), 1.0, places=4)

    def test_downscales_large_images_without_changing_normalized_bbox(self):
        app = FakeApp([FakeFace([50.0, 50.0, 150.0, 150.0], 0.9, [1.0] + [0.0] * 511)])
        analyzer = FaceAnalyzer(app=app, max_edge=100)
        image = Image.new("RGB", (400, 400), "white")
        result = analyzer.analyze(image)
        self.assertEqual(app.seen[0].shape[:2], (100, 100))
        self.assertEqual(len(result), 1)

    def test_worker_detect_faces_returns_none_when_disabled_or_failed(self):
        from florence_worker import QwenMlxAnalyzer

        analyzer = object.__new__(QwenMlxAnalyzer)
        analyzer.face_analysis_disabled = True
        self.assertIsNone(analyzer._detect_faces(Image.new("RGB", (10, 10))))

        class Broken:
            def analyze(self, image):
                raise RuntimeError("boom")

        analyzer.face_analysis_disabled = False
        analyzer.face_analyzer = Broken()
        self.assertIsNone(analyzer._detect_faces(Image.new("RGB", (10, 10))))

        class Working:
            def analyze(self, image):
                return [{"bbox": [0.1, 0.1, 0.2, 0.2]}]

        analyzer.face_analyzer = Working()
        analyzer._ask = lambda *args, **kwargs: "HUMAN"
        self.assertEqual(analyzer._detect_faces(Image.new("RGB", (10, 10))), [{"bbox": [0.1, 0.1, 0.2, 0.2]}])

    def test_worker_rejects_comics_and_uncertain_faces(self):
        from florence_worker import QwenMlxAnalyzer

        analyzer = object.__new__(QwenMlxAnalyzer)
        responses = iter(["HUMAN", "NONHUMAN", "UNCERTAIN"])
        analyzer._ask = lambda *args, **kwargs: next(responses)
        faces = [{"bbox": [0.1 * i, 0.1, 0.2, 0.2]} for i in range(3)]
        self.assertEqual(analyzer._verify_human_faces(Image.new("RGB", (500, 300)), faces), faces[:1])

    def test_tiny_faces_are_not_enlarged_into_unreadable_people(self):
        app = FakeApp([FakeFace([10, 10, 30, 30], 0.99, [1.0] + [0.0] * 511)])
        self.assertEqual(FaceAnalyzer(app=app).analyze(Image.new("RGB", (1000, 1000))), [])


if __name__ == "__main__":
    unittest.main()
