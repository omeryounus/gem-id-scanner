from PIL import Image

from minerals_data import MINERAL_INDEX
from ranking import (
    CONFIDENCE_CAP,
    ON_DEVICE_CAP,
    band_for,
    color_shortlist,
    pair_tests,
    score_candidates,
    separating_tests,
    shortlist_candidates,
    shortlist_minerals,
)

Q, C, A = MINERAL_INDEX["quartz"], MINERAL_INDEX["calcite"], MINERAL_INDEX["amethyst"]


def test_separating_tests_quartz_vs_calcite():
    tests = separating_tests(Q, C)
    names = [t["test"] for t in tests]
    assert names[0] == "Mohs hardness"
    assert tests[0]["a"] == "7" and tests[0]["b"] == "3"
    assert len(tests) <= 4
    assert all({"test", "a", "b", "how"} <= set(t) for t in tests)


def test_separating_tests_acid_when_room():
    # Calcite vs aragonite share most properties, so the acid test fits in the four.
    tests = separating_tests(MINERAL_INDEX["calcite"], MINERAL_INDEX["aragonite"])
    acid = [t for t in tests if t["test"] == "Acid reaction"]
    assert acid and acid[0]["a"] == "fizzes" and acid[0]["b"] == "fizzes"


def test_separating_tests_identical_properties():
    assert separating_tests(Q, A) == []


def test_band_for_boundaries():
    assert band_for(0.96) == "High"
    assert band_for(0.85) == "High"
    assert band_for(0.8499) == "Medium"
    assert band_for(0.6) == "Medium"
    assert band_for(0.59) == "Low"
    assert band_for(0.35) == "Low"
    assert band_for(0.3499) == "Inconclusive"
    assert band_for(0) == "Inconclusive"


def test_shortlist_candidates_have_no_confidence():
    raw = shortlist_candidates([{"id": "nope", "score": 9}, {"id": "amethyst", "score": 0.8},
                                {"id": "fluorite", "score": 0.4}] + [{"id": "quartz", "score": 0.1}] * 6)
    assert raw[0] == {"id": "amethyst", "confidence": 0.0, "why": "Colour match only"}
    assert all(c["confidence"] == 0.0 for c in raw)
    assert len(raw) == 5
    assert shortlist_candidates([]) == []


def test_score_candidates_caps_and_clamps():
    ranked = score_candidates([
        {"id": "ghost", "confidence": 0.99},
        {"id": "quartz", "confidence": 1.7, "why": "clear prism"},
        {"id": "calcite", "confidence": -2},
        {"id": "amethyst", "confidence": 0.5},
    ], CONFIDENCE_CAP)
    c = ranked["candidates"]
    assert [x["mineral_id"] for x in c] == ["quartz", "calcite", "amethyst"]
    assert [x["rank"] for x in c] == [1, 2, 3]
    assert c[0]["confidence_raw"] == 1.0 and c[0]["confidence"] == CONFIDENCE_CAP
    assert c[1]["confidence"] == 0.0
    assert ranked["capped"] is True
    assert ranked["band"] == "High"
    assert ranked["top"] is c[0]
    assert [(t["a"], t["b"]) for t in ranked["separating_tests"]] == [("quartz", "calcite"), ("quartz", "amethyst")]


def test_score_candidates_on_device_cap_and_limit():
    raw = [{"id": i, "confidence": 0.9} for i in ["quartz", "calcite", "amethyst", "fluorite", "topaz", "beryl"]]
    ranked = score_candidates(raw, ON_DEVICE_CAP)
    assert len(ranked["candidates"]) == 5
    assert ranked["top"]["confidence"] == ON_DEVICE_CAP
    assert ranked["band"] == "Medium"
    assert len(ranked["separating_tests"]) == 2


def test_score_candidates_empty():
    ranked = score_candidates([], CONFIDENCE_CAP)
    assert ranked["top"] is None and ranked["candidates"] == []
    assert ranked["band"] == "Inconclusive" and ranked["capped"] is False
    assert ranked["separating_tests"] == [] == pair_tests([])


def test_colour_shortlist_purple():
    colors = color_shortlist(Image.new("RGB", (100, 100), (120, 60, 160)))
    assert colors[0]["color"] == "purple" and colors[0]["share"] == 1.0
    ids = [s["id"] for s in shortlist_minerals(colors)]
    assert "amethyst" in ids
