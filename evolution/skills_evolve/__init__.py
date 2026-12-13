"""Domain-agnostic Skills Evolve method.

Hard boundary: nothing in this package imports a campaign or recognizes any
task-specific concept. A zero-vocabulary test enforces this on every module.
"""

from evolution.skills_evolve.evidence import (
    MAX_EVIDENCE,
    MAX_FILE,
    EvidenceSnapshot,
    within_root,
)
from evolution.skills_evolve.runtime import (
    build_evolution_task,
    evolution_job_config,
    freeze_experience,
)

__all__ = [
    "MAX_EVIDENCE",
    "MAX_FILE",
    "EvidenceSnapshot",
    "within_root",
    "build_evolution_task",
    "evolution_job_config",
    "freeze_experience",
]
