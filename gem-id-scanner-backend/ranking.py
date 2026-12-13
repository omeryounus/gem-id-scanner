"""Catalog ranking helpers shared by every scan route.

Pure functions only (no FastAPI, no database), so they are easy to test.
"""
from __future__ import annotations

from typing import Iterable

from PIL import Image

from minerals_data import MINERAL_INDEX, MINERALS, PALETTE

CONFIDENCE_CAP = 0.96
ON_DEVICE_CAP = 0.70
SHORTLIST_WHY = "Colour match only"


def hmid(m: dict) -> float:
    return sum(m["hardness"]) / 2


def fmt_h(m: dict) -> str:
    a, b = m["hardness"]
    return f"{a:g}" if a == b else f"{a:g}–{b:g}"


def separating_tests(a: dict, b: dict) -> list[dict]:
    tests = []
    if abs(hmid(a) - hmid(b)) >= 1:
        tests.append({"test": "Mohs hardness", "a": fmt_h(a), "b": fmt_h(b),
                      "how": "Scratch against glass (5.5), a steel nail (6.5) or quartz (7)."})
    if a["streak"] != b["streak"]:
        tests.append({"test": "Streak", "a": a["streak"], "b": b["streak"],
                      "how": "Drag across unglazed porcelain and read the powder colour."})
    if abs(a["specific_gravity"] - b["specific_gravity"]) >= 0.4:
        tests.append({"test": "Specific gravity (heft)", "a": f"{a['specific_gravity']:g}", "b": f"{b['specific_gravity']:g}",
                      "how": "Compare weight against a same-size quartz pebble, or weigh in water."})
    if a["cleavage"] != b["cleavage"]:
        tests.append({"test": "Cleavage / fracture", "a": a["cleavage"], "b": b["cleavage"],
                      "how": "Inspect broken edges under a 10× loupe for flat planes."})
    if a["luster"] != b["luster"]:
        tests.append({"test": "Lustre", "a": a["luster"], "b": b["luster"],
                      "how": "Tilt under a single light source and judge the reflection."})
    if a["category"] == "Carbonate" or b["category"] == "Carbonate":
        tests.append({"test": "Acid reaction", "a": "fizzes" if a["category"] == "Carbonate" else "no fizz",
                      "b": "fizzes" if b["category"] == "Carbonate" else "no fizz",
                      "how": "One drop of dilute HCl or vinegar on a fresh surface."})
    return tests[:4]


def band_for(conf: float) -> str:
    if conf >= 0.85:
        return "High"
    if conf >= 0.6:
        return "Medium"
    if conf >= 0.35:
        return "Low"
    return "Inconclusive"


def color_shortlist(img: Image.Image) -> list[dict]:
    small = img.convert("RGB").resize((48, 48))
    w, h = small.size
    small = small.crop((w // 6, h // 6, w - w // 6, h - h // 6))
    counts: dict[str, int] = {}
    pixels = list(getattr(small, "get_flattened_data", small.getdata)())
    for r, g, b in pixels:
        mx, mn = max(r, g, b), min(r, g, b)
        if mx - mn < 22:
            name = "white" if mx > 215 else "black" if mx < 45 else "gray"
        else:
            name = min((k for k in PALETTE if k not in ("white", "black", "gray", "colorless", "metallic")),
                       key=lambda k: sum((x - y) ** 2 for x, y in zip(PALETTE[k], (r, g, b))))
        counts[name] = counts.get(name, 0) + 1
    total = len(pixels)
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])[:4]
    return [{"color": c, "hex": "#%02x%02x%02x" % PALETTE[c], "share": round(n / total, 3)} for c, n in ranked if n / total >= 0.05]


def shortlist_minerals(colors: list[dict]) -> list[dict]:
    scored = []
    for m in MINERALS:
        s = sum(c["share"] for c in colors if c["color"] in m["colors"])
        if s > 0:
            scored.append((s / len(m["colors"]) ** 0.3, m))
    scored.sort(key=lambda x: -x[0])
    return [{"id": m["id"], "score": round(s, 3)} for s, m in scored[:8]]


def shortlist_candidates(shortlist: Iterable[dict]) -> list[dict]:
    """Turn a colour shortlist into candidates with no confidence.

    A colour match is not a model's judgement, so it gets confidence 0 and
    clients show it as a colour match instead of a percentage.
    """
    items = [s for s in shortlist if s.get("id") in MINERAL_INDEX]
    return [{"id": s["id"], "confidence": 0.0, "why": SHORTLIST_WHY} for s in items[:5]]


def pair_tests(candidates: list[dict]) -> list[dict]:
    """Separating tests between the top candidate and the next two."""
    tests = []
    if len(candidates) >= 2:
        a = MINERAL_INDEX[candidates[0]["mineral_id"]]
        for c in candidates[1:3]:
            b = MINERAL_INDEX[c["mineral_id"]]
            tests.append({"a": a["id"], "a_name": a["name"], "b": b["id"], "b_name": b["name"], "tests": separating_tests(a, b)})
    return tests


def score_candidates(raw: Iterable[dict], cap: float = CONFIDENCE_CAP) -> dict:
    """Build the ranked part of an analysis document.

    ``raw`` items are ``{"id", "confidence", "why"}``. Unknown mineral ids are
    dropped, at most five are kept, confidences are clamped to [0, 1] and then
    capped. Returns candidates, top, capped, band, confidence_cap and
    separating_tests.
    """
    candidates = []
    for c in raw:
        if c.get("id") not in MINERAL_INDEX:
            continue
        conf = min(max(float(c.get("confidence") or 0), 0.0), 1.0)
        candidates.append({
            "rank": len(candidates) + 1,
            "mineral_id": c["id"],
            "name": MINERAL_INDEX[c["id"]]["name"],
            "confidence_raw": round(conf, 3),
            "confidence": round(min(conf, cap), 3),
            "why": c.get("why") or "",
        })
        if len(candidates) == 5:
            break
    top = candidates[0] if candidates else None
    return {
        "confidence_cap": cap,
        "top": top,
        "capped": bool(top and top["confidence_raw"] > cap),
        "band": band_for(top["confidence"]) if top else "Inconclusive",
        "candidates": candidates,
        "separating_tests": pair_tests(candidates),
    }
