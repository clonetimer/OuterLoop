"""Shared evolution methods, independent of any campaign or task domain."""

from evolution.skills_evolve.evidence import EvidenceSnapshot
from evolution.skills_evolve.runtime import (
    build_evolution_task,
    evolution_job_config,
    freeze_experience,
)
