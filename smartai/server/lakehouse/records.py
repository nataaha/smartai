"""Capture-level views built from observation rows read out of ClickHouse.

The push feed carries observations only. A *capture* (one shutter press) is
rebuilt by grouping the observations that share `capture_group`, which the push
sets from the payload's `captureId` when the client sends one, else from its
`photoId` (every observation detected in one photo shares it), else from the
`pid` alone.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, get_args

from smartai.core.settings import ObservationSettings
from smartai.server.lakehouse.schema import (
    AssetStatus,
    CaptureLocation,
    CaptureRecord,
    CaptureSummary,
    Category,
    DetectionAttribute,
    Enumerator,
    LocationFlag,
    RecordPhoto,
    ReviewReason,
    TeamRecord,
    ms_to_iso,
)

_CATEGORIES = frozenset(get_args(Category))
_STATUSES = frozenset(get_args(AssetStatus))
_FLAGS = frozenset(get_args(LocationFlag))


def row_doc(row: dict[str, Any]) -> dict[str, Any]:
    """The observation document stored with a row (`{}` for legacy rows)."""
    raw = row.get("doc")
    if not raw:
        return {}
    try:
        doc = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def capture_group_of(doc: dict[str, Any]) -> str:
    return str(doc.get("captureId") or doc.get("photoId") or doc.get("pid"))


@dataclass
class Capture:
    id: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    docs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def first(self) -> dict[str, Any]:
        return self.rows[0]

    @property
    def first_doc(self) -> dict[str, Any]:
        return self.docs[0]

    def values(self, key: str) -> list[Any]:
        return [doc[key] for doc in self.docs if doc.get(key) is not None]

    @property
    def captured_at(self) -> str:
        stamps = [int(ts) for ts in self.values("timestamp") if isinstance(ts, (int, float))]
        if stamps:
            return ms_to_iso(min(stamps)) or ""
        captured = self.first.get("captured_at")
        return captured.isoformat() if isinstance(captured, datetime) else ""

    @property
    def captured_by(self) -> Optional[str]:
        return self.first.get("captured_by")

    @property
    def review_state(self) -> Optional[str]:
        states = {row.get("review_state") for row in self.rows} - {None, ""}
        for state in ("rejected", "approved"):
            if state in states:
                return state
        return None

    @property
    def decision_row(self) -> dict[str, Any]:
        return next((row for row in self.rows if row.get("decided_at")), self.first)


def group_captures(rows: list[dict[str, Any]]) -> list[Capture]:
    """Group observation rows into captures, oldest capture first."""
    captures: dict[str, Capture] = {}
    for row in rows:
        doc = row_doc(row)
        key = row.get("capture_group") or capture_group_of({**doc, "pid": row.get("pid")})
        capture = captures.setdefault(key, Capture(id=key))
        capture.rows.append(row)
        capture.docs.append(doc)
    return sorted(captures.values(), key=lambda c: (c.captured_at, c.id))


# ── review routing ────────────────────────────────────────────────────────────


def review_reason(capture: Capture, settings: ObservationSettings) -> Optional[ReviewReason]:
    """Why a capture needs a supervisor's eye, or None when it does not."""
    flags = {flag for doc in capture.docs for flag in doc.get("flags") or ()}
    accuracies = [float(a) for a in capture.values("accuracy") if isinstance(a, (int, float))]
    worst_accuracy = max(accuracies) if accuracies else None
    if {"gps_unverified", "mock_location"} & flags or (
        worst_accuracy is not None and worst_accuracy > settings.review_max_accuracy_m
    ):
        return ReviewReason(kind="gps_unverified", accuracy_m=worst_accuracy)

    confidences = [
        float(c)
        for doc in capture.docs
        for c in (doc.get("confidence", doc.get("detectionConfidence")),)
        if isinstance(c, (int, float)) and not doc.get("manual")
    ]
    if confidences and min(confidences) < settings.review_low_confidence:
        return ReviewReason(kind="low_confidence", confidence=min(confidences))

    if "duplicate_nearby" in flags:
        return ReviewReason(kind="duplicate")

    # Statuses the enumerator changed against what the model suggested.
    suggested = {s for doc in capture.docs for s in doc.get("suggestedStatuses") or ()}
    chosen = {s for doc in capture.docs for s in doc.get("statuses") or ()}
    total = len(suggested | chosen)
    edited = len(suggested ^ chosen)
    if suggested and total and edited / total >= settings.review_heavy_edit_ratio:
        return ReviewReason(kind="heavy_edits", edited=edited, total=total)
    return None


# ── team records ──────────────────────────────────────────────────────────────


def _category(capture: Capture, settings: ObservationSettings) -> str:
    for value in capture.values("category"):
        if value in _CATEGORIES:
            return value
    row_category = capture.first.get("category")
    return row_category if row_category in _CATEGORIES else settings.default_category


def title_of(capture: Capture, settings: ObservationSettings) -> str:
    labels = list(dict.fromkeys(str(label) for label in capture.values("label")))
    title = _category(capture, settings).capitalize()
    if labels:
        title = f"{title} · {', '.join(labels)}"
    if len(capture.rows) > 1:
        title = f"{title} ×{len(capture.rows)}"
    return title


def enumerator_of(capture: Capture) -> Optional[Enumerator]:
    sub = capture.captured_by
    if not sub:
        return None
    return Enumerator(id=sub, name=capture.first.get("captured_by_name") or sub)


def _confidence_band(value: Any) -> Optional[str]:
    if not isinstance(value, (int, float)):
        return None
    return "high" if value >= 0.8 else "medium" if value >= 0.5 else "low"


def _attributes(capture: Capture) -> list[DetectionAttribute]:
    attributes = [DetectionAttribute(key="countInFrame", value=str(len(capture.rows)), source="ai")]
    for doc in capture.docs:
        height = doc.get("heightM")
        if isinstance(height, (int, float)):
            source = str((doc.get("position") or {}).get("source") or "")
            attributes.append(
                DetectionAttribute(
                    key="estimatedHeight",
                    value=f"{height:.1f} m",
                    source="ar" if source.startswith("ar") else "sensor",
                    confidence=_confidence_band(doc.get("confidence")),
                )
            )
            break
    return attributes


def team_record(capture: Capture, settings: ObservationSettings) -> TeamRecord:
    doc, row = capture.first_doc, capture.first
    category = _category(capture, settings)
    title = title_of(capture, settings)
    enumerator = enumerator_of(capture)
    captured_at = capture.captured_at
    flags = list(
        dict.fromkeys(flag for d in capture.docs for flag in d.get("flags") or () if flag in _FLAGS)
    )
    accuracy = doc.get("accuracy", row.get("gps_accuracy_m"))
    comment = next((str(c) for c in capture.values("comment") if c), "")
    linked = next(iter(capture.values("linkedAssetId")), None)
    photos = list(dict.fromkeys(r["photo_url"] for r in capture.rows if r.get("photo_url")))

    summary = CaptureSummary(
        id=capture.id,
        category=category,
        title=title,
        detail=comment or None,
        asset_id=linked,
        captured_at=captured_at,
        accuracy_m=float(accuracy) if isinstance(accuracy, (int, float)) else 0.0,
        flagged=bool(flags) or review_reason(capture, settings) is not None,
        captured_by=enumerator,
    )
    record = CaptureRecord(
        id=capture.id,
        category=category,
        title=title,
        asset_id=linked,
        captured_at=captured_at,
        photos=[RecordPhoto(uri=url) for url in photos],
        location=CaptureLocation(
            latitude=float(doc.get("latitude", row.get("lat"))),
            longitude=float(doc.get("longitude", row.get("lon"))),
            accuracy=accuracy if isinstance(accuracy, (int, float)) else None,
            altitude=doc.get("altitude", row.get("altitude_m")),
            flags=flags,
        ),
        attributes=_attributes(capture),
        statuses=list(
            dict.fromkeys(s for d in capture.docs for s in d.get("statuses") or () if s in _STATUSES)
        ),
        suggested_statuses=list(
            dict.fromkeys(
                s for d in capture.docs for s in d.get("suggestedStatuses") or () if s in _STATUSES
            )
        ),
        functional=next(
            (f for f in capture.values("functional") if f in ("yes", "no", "unknown")), "unknown"
        ),
        comment=comment,
        pole_ids=[str(r["pid"]) for r in capture.rows if r.get("pid")],
        captured_by=enumerator,
    )
    return TeamRecord(summary=summary, record=record)
