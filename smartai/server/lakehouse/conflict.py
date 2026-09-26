"""Server-side conflict handling for pushed observations.

The client resolves conflicts itself (`ConflictResolver.ts`) and pushes the merged
result with a clock that dominates both versions, so the server only has to make
sure it never goes backwards:

1. the stored clock dominates the incoming one: keep the stored version;
2. the incoming clock dominates, or they are equal: store the incoming version;
3. the clocks are concurrent: store the field-level merge (`merge_fields`, a port
   of the client's `mergeFields`);
4. either side has no clock: the later `updatedAt` wins.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from smartai.server.lakehouse.schema import iso_to_ms

Ordering = Literal["BEFORE", "AFTER", "EQUAL", "CONCURRENT"]
Resolution = Literal["keep", "store", "merge"]

#: Version stamps, merged by their own rules rather than per field.
_META_KEYS = frozenset({"vc", "fieldUpdatedAt", "updatedAt", "deviceId", "deleted"})


def compare_vc(a: dict[str, int], b: dict[str, int]) -> Ordering:
    """How clock `a` relates to clock `b`."""
    gt = lt = False
    for key in a.keys() | b.keys():
        av, bv = a.get(key, 0), b.get(key, 0)
        gt |= av > bv
        lt |= av < bv
    if gt and lt:
        return "CONCURRENT"
    if gt:
        return "AFTER"
    if lt:
        return "BEFORE"
    return "EQUAL"


def max_vc(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {key: max(a.get(key, 0), b.get(key, 0)) for key in a.keys() | b.keys()}


def _clock(doc: dict[str, Any]) -> dict[str, int]:
    vc = doc.get("vc")
    return {str(k): int(v) for k, v in vc.items()} if isinstance(vc, dict) else {}


def _updated_ms(doc: dict[str, Any]) -> int:
    return iso_to_ms(doc.get("updatedAt")) or 0


def merge_fields(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Field-level merge of two concurrent versions.

    Each field takes the side whose `fieldUpdatedAt[k]` is later, falling back to
    that side's `updatedAt`; a tie goes to the higher `deviceId`. `deleted` is an
    OR and `vc` the element-wise max.
    """
    ta, tb = _updated_ms(a), _updated_ms(b)
    fa = a.get("fieldUpdatedAt") or {}
    fb = b.get("fieldUpdatedAt") or {}
    da, db = str(a.get("deviceId") or ""), str(b.get("deviceId") or "")

    merged: dict[str, Any] = {}
    for key in (a.keys() | b.keys()) - _META_KEYS:
        time_a, time_b = fa.get(key, ta), fb.get(key, tb)
        source = a if time_a > time_b or (time_a == time_b and da > db) else b
        if key in source:
            merged[key] = source[key]

    merged["deleted"] = bool(a.get("deleted")) or bool(b.get("deleted"))
    merged["vc"] = max_vc(_clock(a), _clock(b))
    if fa or fb:
        merged["fieldUpdatedAt"] = {
            key: max(fa.get(key, 0), fb.get(key, 0)) for key in fa.keys() | fb.keys()
        }
    later = a if ta > tb else b
    merged["updatedAt"] = later.get("updatedAt")
    merged["deviceId"] = later.get("deviceId")
    return merged


def resolve(
    stored: Optional[dict[str, Any]], incoming: dict[str, Any]
) -> tuple[Resolution, dict[str, Any]]:
    """What to store for `incoming`, given the `stored` latest version (if any)."""
    if stored is None:
        return "store", incoming

    stored_vc, incoming_vc = _clock(stored), _clock(incoming)
    if not stored_vc or not incoming_vc:
        if _updated_ms(stored) > _updated_ms(incoming):
            return "keep", stored
        return "store", incoming

    ordering = compare_vc(incoming_vc, stored_vc)
    if ordering == "BEFORE":
        return "keep", stored
    if ordering in ("AFTER", "EQUAL"):
        return "store", incoming
    return "merge", merge_fields(stored, incoming)
