"""Runtime — one place where every component is wired together.

Server, CLI and tests all build a Runtime and share it.
"""
from __future__ import annotations

from .approvals import ApprovalManager
from .config import DB_PATH, load_settings
from .eventbus import EventBus
from .llm.registry import ProviderRegistry
from .memory.learner import Learner
from .memory.store import Store
from .orchestrator import Orchestrator


class Runtime:
    def __init__(self):
        self.settings = load_settings()
        self.store = Store(DB_PATH)
        self.bus = EventBus()
        self.providers = ProviderRegistry()
        self.approvals = ApprovalManager(self.bus)
        self.learner = Learner(self.store, self.providers, self.settings)
        from ..agents import AgentRegistry
        self.agents = AgentRegistry()
        self.orchestrator = Orchestrator(
            self.store, self.bus, self.providers, self.learner, self.approvals, self.agents
        )

    def refresh_settings(self) -> dict:
        self.settings = load_settings()
        self.learner.settings = self.settings
        return self.settings
