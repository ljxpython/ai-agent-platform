"""Compatibility re-export shim; canonical modes live in runtime_service.runtime.modes."""

from runtime_service.runtime.modes import (
    MODES,
    AgentMode,
    ModeName,
    apply_reasoning,
    resolve_mode,
)

__all__ = ["AgentMode", "MODES", "ModeName", "apply_reasoning", "resolve_mode"]
