"""Stage 2+ multi-tenancy seam. Stage 1 operates in a single local workspace."""

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: str = "default"
