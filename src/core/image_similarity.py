"""Perceptual image similarity with anchor-based grouping.

Criterion
---------
* Each image gets a 64-bit difference hash (dHash: 9x8 greyscale gradient).
* A file joins a group only when its Hamming distance to the group's ANCHOR (the first file
  of the group) is within VARIANT_THRESHOLD and the aspect ratios agree within ASPECT_TOLERANCE.
* Members are never joined through other members. A~B~C therefore cannot merge A and C
  into one family unless A and C are themselves close.
* Images whose greyscale values barely vary (blank or flat-colour images) carry no usable
  signal and are excluded from grouping.
* Identical hashes at the same aspect ratio join their anchor directly, without a search.

Tiers: distance 0 'near_identical', up to 3 'likely_variant', up to 6 'possible_variant'.

Limitations (documented, not hidden)
-----------------------------------
* dHash is sensitive to large crops, rotations and strong colour edits: those are false negatives.
* Two unrelated scenes with similar gradients can still be close: false positives. Every group is
  therefore review-only and is never a basis for deletion.
* Candidate anchors per hash band are capped at MAX_BAND_ANCHORS to keep degenerate inputs linear.
  A capped band can miss a true variant (false negative) but never causes quadratic work.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

VARIANT_THRESHOLD = 6
ASPECT_TOLERANCE = 0.03
MAX_BAND_ANCHORS = 64
UNIFORM_SPREAD = 8
_BANDS = 8


def dhash(image):
    """Return (64-bit hash, 72 greyscale samples) for a PIL image."""
    samples = list(image.convert('L').resize((9, 8)).getdata())
    value = 0
    for y in range(8):
        for x in range(8):
            value = (value << 1) | int(samples[y * 9 + x] > samples[y * 9 + x + 1])
    return value, samples


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def is_low_information(samples) -> bool:
    return max(samples) - min(samples) <= UNIFORM_SPREAD


def tier_for(distance: int):
    if distance == 0:
        return 'near_identical'
    if distance <= 3:
        return 'likely_variant'
    if distance <= VARIANT_THRESHOLD:
        return 'possible_variant'
    return None


@dataclass
class Group:
    anchor: int
    members: list[int] = field(default_factory=list)
    distances: dict[int, int] = field(default_factory=dict)


@dataclass
class GroupingResult:
    groups: list[Group]
    unassigned: list[int]
    comparisons: int


def _candidates(value: int, bands) -> list[int]:
    seen: set[int] = set()
    for offset in range(_BANDS):
        seen.update(bands[offset].get((value >> (8 * offset)) & 255, ()))
    return sorted(seen)


def group_by_anchor(items, threshold: int = VARIANT_THRESHOLD,
                    max_band_anchors: int = MAX_BAND_ANCHORS) -> GroupingResult:
    """Group (hash, aspect) items around anchors. Input order decides which file is the anchor."""
    anchors: list[int] = []
    anchor_by_key: dict[tuple[int, float], int] = {}
    bands = [dict() for _ in range(_BANDS)]
    joined: dict[int, tuple[int, int]] = {}
    comparisons = 0
    for index, (value, aspect) in enumerate(items):
        key = (value, round(aspect, 2))
        if key in anchor_by_key:
            joined[index] = (anchor_by_key[key], 0)
            continue
        best = None
        for candidate in _candidates(value, bands):
            comparisons += 1
            other_value, other_aspect = items[candidate]
            if abs(aspect / other_aspect - 1) > ASPECT_TOLERANCE:
                continue
            distance = hamming(value, other_value)
            if distance <= threshold and (best is None or distance < best[1]):
                best = (candidate, distance)
        if best is not None:
            joined[index] = best
            continue
        anchors.append(index)
        anchor_by_key[key] = index
        for offset in range(_BANDS):
            bucket = bands[offset].setdefault((value >> (8 * offset)) & 255, [])
            if len(bucket) < max_band_anchors:
                bucket.append(index)
    members_of: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for index, (anchor, distance) in joined.items():
        members_of[anchor].append((index, distance))
    groups: list[Group] = []
    grouped: set[int] = set()
    for anchor in anchors:
        if anchor not in members_of:
            continue
        group = Group(anchor=anchor, members=[anchor], distances={anchor: 0})
        for index, distance in sorted(members_of[anchor]):
            group.members.append(index)
            group.distances[index] = distance
        groups.append(group)
        grouped.update(group.members)
    unassigned = [i for i in range(len(items)) if i not in grouped]
    return GroupingResult(groups=groups, unassigned=unassigned, comparisons=comparisons)
