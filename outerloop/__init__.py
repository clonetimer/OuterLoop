"""OuterLoop: evidence-first external content evolution."""

from .content import AssetKind, ContentAsset, ContentManifest
from .evidence import EvidenceSnapshot
from .gates import GatePolicy, GateResult, evaluate_gate
from .paired import PairedReport, compare_rows

__all__ = [
    "AssetKind", "ContentAsset", "ContentManifest", "EvidenceSnapshot",
    "GatePolicy", "GateResult", "PairedReport", "compare_rows", "evaluate_gate",
]
__version__ = "0.1.0.dev1"
