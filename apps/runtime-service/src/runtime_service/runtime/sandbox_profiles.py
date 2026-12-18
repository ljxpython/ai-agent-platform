"""Declarative sandbox execution profiles per deployed graph."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SandboxGraphProfile:
    """Declarative sandbox image, protection, and packaged asset locations per graph."""

    protected: bool = False
    image_env: str = "RUNTIME_WORKSPACE_IMAGE"
    default_image: str = "runtime-agent-workspace:p5"
    skills_package: str | None = None
    mount_skills_in_terminal: bool = False
    examples_package: str | None = None


_DEFAULT_SANDBOX_PROFILE = SandboxGraphProfile()
_SANDBOX_GRAPH_PROFILES: dict[str, SandboxGraphProfile] = {
    "dearflow_agent": SandboxGraphProfile(
        protected=True,
        image_env="RUNTIME_WORKSPACE_IMAGE",
        default_image="runtime-agent-workspace:p5",
        skills_package="runtime_service.services.dearflow_agent",
        mount_skills_in_terminal=True,
    ),
    "showcase_demo": SandboxGraphProfile(
        protected=False,
        image_env="RUNTIME_SHOWCASE_IMAGE",
        default_image="python:3.13-slim",
        skills_package="runtime_service.services.demo.showcase_demo",
        mount_skills_in_terminal=False,
        examples_package="runtime_service.services.demo.showcase_demo",
    ),
}


def sandbox_graph_profile(graph_id: str | None) -> SandboxGraphProfile:
    """Return sandbox execution profile for `graph_id`, falling back to safe defaults."""
    if not graph_id:
        return _DEFAULT_SANDBOX_PROFILE
    return _SANDBOX_GRAPH_PROFILES.get(graph_id, _DEFAULT_SANDBOX_PROFILE)


__all__ = ["SandboxGraphProfile", "sandbox_graph_profile"]
