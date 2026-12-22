import json
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from scripts.florence_worker import QwenMlxAnalyzer
from scripts.visual_identification import parse_identification


def result(**changes):
    data = {"caption": "Stone terraces surround ancient buildings in the mountains.",
            "objects": ["ruins", "mountain"], "building_types": ["Inca ruins"],
            "architectural_features": ["stone terraces", "trapezoidal doorways"],
            "ocr_text": None, "landmarks": [{"name": "Machu Picchu", "kind": "archaeological_site",
                "confidence": "high", "evidence": ["Huayna Picchu peak behind the citadel", "Stepped terraces below stone buildings"]}]}
    data.update(changes)
    return data


def analyzer(profile="balanced", replies=None):
    a = object.__new__(QwenMlxAnalyzer)
    a.max_image_edge = 1024
    a.analysis_profile = profile
    a.model_id = "test-qwen"
    a._ask = Mock(side_effect=replies or [json.dumps(result())])
    a.release_memory = Mock()
    return a


def test_discovers_new_landmark_without_location_metadata_in_one_pass():
    a = analyzer()
    job = SimpleNamespace(id="a", filename="a.jpg")
    with Image.new("RGB", (8, 8)) as image:
        output = a.analyze(job, image)
    assert a._ask.call_count == 1
    visual = output["scene_json"]["visual_identification"]
    assert visual["candidates"][0]["name"] == "Machu Picchu"
    assert visual["candidates"][0]["confidence_source"] == "model_self_reported"
    assert visual["status"] == "unverified" and visual["gps_update_allowed"] is False
    assert "machu picchu" in output["tags_json"]
    assert "stone terraces" in output["tags_json"]
    assert output["objects_json"] == ["ruins", "mountain"]
    # Older backend versions automatically promote these fields into locations.
    assert output["landmarks_json"] == [] and "place_hint" not in output["scene_json"]
    assert not {"latitude", "longitude", "place", "landmark"} & output.keys()


@pytest.mark.parametrize("raw", ['{"caption": "truncated', '[]', '{"caption":123}', 'plain text'])
def test_invalid_json_is_not_indexed_as_caption(raw):
    a = analyzer(replies=[raw, "A stone church has two towers."])
    with Image.new("RGB", (8, 8)) as image:
        output = a.analyze(SimpleNamespace(id="a", filename="a.jpg"), image)
    assert output["caption_ai"] == "A stone church has two towers."
    assert output["landmarks_json"] == []
    assert output["scene_json"]["visual_identification_status"] == "caption_only"


def test_rejects_evidenceless_or_malformed_candidates_and_deduplicates():
    good = result()["landmarks"][0]
    raw = result(landmarks=[dict(good, confidence=[]), dict(good, kind={}),
                           dict(good, evidence=["a building"]), good, dict(good, name="MACHU PICCHU")])
    parsed = parse_identification(json.dumps(raw))
    assert len(parsed["candidates"]) == 1
    assert parse_identification('```json\n'+json.dumps(raw)+'\n```')["caption"] == raw["caption"]


def test_medium_confidence_name_stays_in_review_metadata_only():
    data = result();data["landmarks"][0]["confidence"] = "medium"
    a = analyzer(replies=[json.dumps(data)])
    with Image.new("RGB", (8, 8)) as image:
        output = a.analyze(SimpleNamespace(id="a", filename="a.jpg"), image)
    assert "machu picchu" not in output["tags_json"]
    assert output["scene_json"]["visual_identification"]["candidates"][0]["confidence"] == "medium"


def test_non_landmark_photo_keeps_empty_candidates():
    parsed = parse_identification(json.dumps(result(landmarks=[], building_types=[], architectural_features=[])))
    assert parsed["candidates"] == []


def test_fast_profile_remains_one_caption_pass():
    a = analyzer(profile="fast", replies=["A church has a stone tower."])
    with Image.new("RGB", (8, 8)) as image:
        output = a.analyze(SimpleNamespace(id="a", filename="a.jpg"), image)
    assert a._ask.call_count == 1 and "church" in output["tags_json"]



def test_opt_in_deep_review_consolidates_detail_and_ocr_into_one_pass():
    detailed = result(
        caption="Detailed stone terraces and trapezoidal doorways surround ancient buildings below a steep peak.",
        ocr_text="SANTIAGO",
    )
    a = analyzer(replies=[json.dumps(detailed)])
    a.deep_review_ids = {'deep-photo'}
    with Image.new('RGB', (80, 60)) as image:
        output = a.analyze(SimpleNamespace(id='deep-photo', filename='deep.jpg'), image)
    assert a._ask.call_count == 1
    assert output['caption_dense'].startswith('Detailed stone')
    assert output['ocr_text'] == 'SANTIAGO'
    assert output['scene_json']['deep_review']['max_image_edge'] == 2048
    assert output['scene_json']['deep_review']['ocr_crops'] == 0
    assert output['scene_json']['deep_review']['gps_auto_apply'] is False
    assert output['landmarks_json'] == []
    prompt = a._ask.call_args.args[0]
    assert "3 to 4 detailed factual sentences" in prompt
    assert "clearly readable sign or label text" in prompt
