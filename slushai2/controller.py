"""Minor driving intelligence for the inject-ratio pipeline.

A small deterministic controller, NOT full driving intelligence: Gary's
intelligence-to-communication equation / LLMBuilder 3.0 does not exist
yet and nothing here claims it does. This controller only senses plain
quality signals, self-checks them against each other (sentinel-style:
two agreeing checks fuse a decision, conflict holds instead of
guessing), and chooses the TripoSR inject ratio plus cleanup /
multi-view / remesh / texture decisions. Every decision leaves a plain
record: signals, checks, hold-or-fuse, ratio, reasons.
"""
from .inject import silhouette_iou, depth_agreement
from .mesh import stats

class InjectHold(RuntimeError):
    """Controller held instead of guessing; carries the decision record."""
    def __init__(self, record):
        super().__init__("inject controller HOLD: " + "; ".join(record["reasons"]))
        self.record = record

def sense(cleanup=None, guide=None, strong=None, strong_available=False):
    s = {"strong_available": bool(strong_available or strong is not None)}
    if cleanup:
        px = cleanup.get("subject_pixels", 0)
        s["subject_pixels"] = px
        s["reference_ambiguous"] = px < 500
    if guide is not None:
        g = stats(guide); s["guide"] = g
        s["guide_solid"] = bool(g["watertight"] and g["components"] == 1)
    if strong is not None:
        s["strong"] = stats(strong)
    if guide is not None and strong is not None:
        s["silhouette_iou"] = round(silhouette_iou(guide, strong), 4)
        s["depth_agreement"] = round(depth_agreement(guide, strong), 4)
        s["detail_gap"] = round(strong.triangles / max(guide.triangles, 1), 2)
    return s

def decide(signals, explicit_ratio=None):
    """Return decision record. ratio is None exactly when action=='hold'
    (and no explicit ratio overrides the hold by Gary's hand)."""
    checks, reasons = [], []
    def check(name, verdict, detail):
        checks.append({"name": name, "verdict": verdict, "detail": detail})

    has_guide = "guide" in signals
    has_strong = signals.get("strong_available", False)
    iou = signals.get("silhouette_iou")

    if signals.get("reference_ambiguous"):
        check("reference", "conflict", "subject too small/ambiguous after cleanup")
    if has_guide:
        if signals["guide_solid"]:
            check("guide_integrity", "trust_guide", "guide watertight, one component")
        else:
            check("guide_integrity", "trust_strong", "guide open or multi-component (draft-grade)")
    if iou is not None:
        if iou >= 0.75:
            check("agreement", "trust_guide", f"silhouette IoU {iou} corroborates guide shape")
        elif iou <= 0.40:
            check("agreement", "trust_strong", f"silhouette IoU {iou}: guide diverges from strong")
        else:
            check("agreement", "neutral", f"silhouette IoU {iou} mid-range")
        # second source: depth must not flatly contradict silhouette
        da = signals.get("depth_agreement", 0)
        if (iou >= 0.75 and da < 0.5) or (iou <= 0.40 and da > 0.9):
            check("depth_self_check", "conflict",
                  f"depth agreement {da} contradicts silhouette IoU {iou}")
        else:
            check("depth_self_check", "neutral", f"depth agreement {da} consistent")
    if signals.get("detail_gap", 0) >= 8:
        check("detail_gap", "trust_strong",
              f"strong has {signals['detail_gap']}x guide triangles; cap guide pull")

    trust_g = sum(c["verdict"] == "trust_guide" for c in checks)
    trust_s = sum(c["verdict"] == "trust_strong" for c in checks)
    conflict = any(c["verdict"] == "conflict" for c in checks)

    ratio, action = None, "fuse"
    if not has_guide and not has_strong:
        action = "hold"; reasons.append("no guide and no strong generator available")
    elif not has_guide:
        ratio = 0.0; reasons.append("no TripoSR guide: strong reconstructs freely")
    elif not has_strong:
        ratio = 1.0; reasons.append("no strong generator: TripoSR draft only, flagged draft-grade")
    elif conflict:
        action = "hold"; reasons.append("self-check conflict: signals disagree, holding instead of guessing")
    elif trust_g >= 1 and iou is not None and iou <= 0.40:
        # guide looks solid yet strongly disagrees with strong: which is
        # right is genuinely ambiguous — sentinel hold, ask for evidence.
        action = "hold"
        reasons.append("solid guide strongly disagrees with strong mesh; ambiguous, needs multi-view/reference evidence")
    else:
        ratio = 0.5
        if signals.get("guide_solid"): ratio += 0.2; reasons.append("solid guide raises ratio")
        else: ratio -= 0.2; reasons.append("draft-grade guide lowers ratio")
        if iou is not None and iou >= 0.75: ratio += 0.15; reasons.append("corroborated silhouette raises ratio")
        if signals.get("detail_gap", 0) >= 8: ratio -= 0.1; reasons.append("detail gap caps ratio")
        ratio = round(min(0.75, max(0.1, ratio)), 3)

    if explicit_ratio is not None:
        if not 0.0 <= explicit_ratio <= 1.0: raise ValueError("inject ratio must be in [0,1]")
        reasons.append(f"explicit ratio {explicit_ratio} overrides controller"
                       + (" (hold overridden by hand)" if action == "hold" else ""))
        ratio, action = float(explicit_ratio), "fuse"

    # Feather profile: fused confidence feather is the measured
    # default (FEATHER-PIPELINES.md); a huge detail gap leans on the
    # frequency feather so strong detail is not dragged into draft
    # blob; no guide means nothing to feather.
    if not has_guide or ratio == 0.0:
        feather_method = "uniform"
    elif signals.get("detail_gap", 0) >= 8 and (iou or 0) >= 0.75:
        feather_method = "frequency"
    else:
        feather_method = "fused"
    decisions = {
        "feather": feather_method,
        "cleanup": "always (background-inversion guard)",
        "multiview_synthesis": ("recommended: low ratio, strong needs back/side evidence"
                                if ratio is not None and ratio < 0.4 else
                                "optional: guide shape carries more of the form"),
        "remesh": "preset target; subdivision preserves injected shape",
        "texture": "preset tier; separate pass after shape settles",
        "gpu": "pool only when worker lanes full; Colab first, Kaggle reserve",
    }
    return {"action": action, "ratio": ratio,
            "feather_method": feather_method, "signals": signals,
            "checks": checks, "trust_guide": trust_g, "trust_strong": trust_s,
            "decisions": decisions, "reasons": reasons,
            "intelligence": "minor controller only; no driving intelligence claimed"}
