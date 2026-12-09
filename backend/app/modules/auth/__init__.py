"""Stage 2+ authentication seam. Stage 1 runs strictly single-user with no auth."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SingleUserContext:
    user_id: str = "local-owner"
    is_authenticated: bool = True
