"""Explanation-only provenance. A future adapter needs an approved source contract."""

from enum import StrEnum

from core.engine.catalog import list_models

from .tools.measure import REVISION, VENDOR_ENGINE


class Decision(StrEnum):
    RULE = "rule"
    LEARNED = "learned"
    UNKNOWN = "unknown"


def origin(segment) -> Decision:
    # Only active V2.5 contracts are recognized. Tests inject LEARNED at this seam.
    if segment.source == "vendor":
        if any(segment.model.name == model.engine and segment.hazard_type in model.hazard_types
               for model in list_models()):
            return Decision.RULE
        if segment.model.name == VENDOR_ENGINE and segment.model.version == REVISION:
            return Decision.RULE
    return Decision.UNKNOWN
