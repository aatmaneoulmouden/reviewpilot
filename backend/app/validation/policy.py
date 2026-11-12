"""Server-owned admission and limits. No PR, model, or client settings enter this policy."""

from dataclasses import dataclass
from types import MappingProxyType

from app.validation.contracts import ToolId


@dataclass(frozen=True)
class Tool:
    id: ToolId
    version: str
    rule: str
    category: str
    finding_title: str
    message: str
    arguments: tuple[str, ...]


TOOLS = MappingProxyType({
    "ruff": Tool("ruff", "0.11.13", "F821", "Correctness", "undefined name",
                 "Ruff reported an undefined name.",
                 ("check", "--isolated", "--ignore-noqa", "--no-cache", "--target-version=py311",
                  "--output-format=json", "--select=F821")),
    "bandit": Tool("bandit", "1.7.9", "B506", "Security", "unsafe yaml loader",
                   "Bandit reported an unsafe YAML loader.",
                   ("--ini", "/opt/reviewpilot/bandit.ini", "--ignore-nosec", "--format", "json",
                    "--tests", "B506")),
})


@dataclass(frozen=True)
class Limits:
    snapshot_seconds: int = 10
    tool_seconds: int = 8
    cpu_millicores: int = 1000
    memory_bytes: int = 256 * 1024 * 1024
    max_processes: int = 16
    disk_bytes: int = 16 * 1024 * 1024
    output_bytes: int = 32_768
    max_tree_entries: int = 10_000
    max_files: int = 8
    max_file_bytes: int = 65_536
    max_source_bytes: int = 262_144
    max_concurrent_per_review: int = 1
    network_allowed: bool = False
    dependency_install_allowed: bool = False


LIMITS = Limits()
