"""OuterLoop: evidence-first external content evolution."""

from .content import AssetKind, ContentAsset, ContentManifest
from .evidence import EvidenceSnapshot
from .experience import ExperienceSpec, freeze_experience
from .gates import GatePolicy, GateResult, evaluate_gate
from .inspect_campaign import run_paired_inspect
from .isolation import check_isolation, require_isolation
from .model_relay import (
    allowed_paths,
    check_base_url,
    forward_headers,
    gateway_target,
    validate_request,
)
from .paired import PairedReport, bootstrap_mean_delta_ci, compare_rows
from .proposal import CandidateProposal, propose_content
from .registry import ContentRegistry

__all__ = [
    "AssetKind",
    "ContentAsset",
    "ContentManifest",
    "ContentRegistry",
    "CandidateProposal",
    "EvidenceSnapshot",
    "ExperienceSpec",
    "GatePolicy",
    "GateResult",
    "PairedReport",
    "allowed_paths",
    "bootstrap_mean_delta_ci",
    "check_base_url",
    "check_isolation",
    "compare_rows",
    "evaluate_gate",
    "forward_headers",
    "freeze_experience",
    "gateway_target",
    "propose_content",
    "require_isolation",
    "run_paired_inspect",
    "validate_request",
]
__version__ = "0.1.0.dev1"
