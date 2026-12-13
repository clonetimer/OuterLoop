"""OuterLoop: evidence-first external content evolution."""

from .content import AssetKind, ContentAsset, ContentManifest
from .evidence import EvidenceSnapshot
from .gates import GatePolicy, GateResult, evaluate_gate
from .paired import PairedReport, bootstrap_mean_delta_ci, compare_rows
from .registry import ContentRegistry

__all__ = [
    "AssetKind",
    "ContentAsset",
    "ContentManifest",
    "ContentRegistry",
    "EvidenceSnapshot",
    "GatePolicy",
    "GateResult",
    "PairedReport",
    "bootstrap_mean_delta_ci",
    "compare_rows",
    "evaluate_gate",
]
__version__ = "0.1.0.dev1"
