"""Stage 3 queue, pacing, suppression, and template seams.

Stage 1 uses inline FastAPI background execution via SendDispatcher.
"""

from __future__ import annotations

from typing import Protocol


class SendDispatcher(Protocol):
    def dispatch_batch(self, batch_id: str) -> None: ...


class PacingPolicyPort(Protocol):
    def delay_for_domain(self, domain: str) -> float: ...


class SuppressionPort(Protocol):
    def is_suppressed(self, email: str) -> bool: ...


class TemplateEnginePort(Protocol):
    def render_invoice_html(self, context: dict) -> str: ...
