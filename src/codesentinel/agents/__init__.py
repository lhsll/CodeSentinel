"""Multi-agent system: orchestrator plus specialised agents."""

from codesentinel.agents.analysts import (
    ArchitectureAgent,
    BugHunterAgent,
    CodeQualityAgent,
    CompatibilityAgent,
    PerformanceAgent,
)
from codesentinel.agents.base import AgentContext, AgentResult, AgentSpec, BaseAgent
from codesentinel.agents.orchestrator import OrchestratorAgent
from codesentinel.agents.repair_agent import RepairAgent
from codesentinel.agents.review_agent import ReviewAgent
from codesentinel.agents.test_agent import TestAgent

__all__ = [
    "AgentContext",
    "AgentResult",
    "AgentSpec",
    "ArchitectureAgent",
    "BaseAgent",
    "BugHunterAgent",
    "CodeQualityAgent",
    "CompatibilityAgent",
    "OrchestratorAgent",
    "PerformanceAgent",
    "RepairAgent",
    "ReviewAgent",
    "TestAgent",
]
