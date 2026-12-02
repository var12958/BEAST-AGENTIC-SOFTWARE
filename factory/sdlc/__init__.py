"""Complete configurable software-development lifecycle support."""

__all__ = [
    "ArchitectureArtifact",
    "CommandResult",
    "DecompositionArtifact",
    "ReviewFinding",
    "RequirementsArtifact",
    "SecurityFinding",
    "SdlcManager",
    "ValidationRunner",
]


def __getattr__(name: str):
    if name in {
        "ArchitectureArtifact",
        "DecompositionArtifact",
        "RequirementsArtifact",
        "ReviewFinding",
        "SecurityFinding",
    }:
        from factory.sdlc import artifacts

        return getattr(artifacts, name)
    if name in {"CommandResult", "ValidationRunner"}:
        from factory.sdlc import validation

        return getattr(validation, name)
    if name == "SdlcManager":
        from factory.sdlc.manager import SdlcManager

        return SdlcManager
    raise AttributeError(name)
