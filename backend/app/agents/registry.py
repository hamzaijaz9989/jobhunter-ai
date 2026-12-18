"""Agent registry. Planned agents are listed honestly as not implemented."""
from __future__ import annotations

from pydantic import BaseModel

from app.agents.base import Agent, AgentContext, PlannedAgent
from app.agents.company_agent import CompanyInvestigationAgent
from app.agents.discovery_agents import (DuplicateDetectionAgent, JobDiscoveryAgent, JobFreshnessAgent,
                                         JobMatchingAgent)
from app.agents.profile_agent import ProfileIntelligenceAgent
from app.agents.resume_agents import QARiskAgent, ResumeArchitectAgent


class _HealthIn(BaseModel):
    pass


class _HealthOut(BaseModel):
    services: dict[str, dict]


class SystemHealthAgent(Agent):
    """Internal maintenance agent: probes local services and records health."""

    name = "system_health"
    title = "System Health Check"
    responsibility = "Probes backend dependencies (database, n8n, Ollama, model keys) and records health."
    phase = 1
    input_model = _HealthIn
    output_model = _HealthOut

    def run(self, ctx: AgentContext, inp: BaseModel) -> _HealthOut:
        from app.services.health import probe_all

        return _HealthOut(services=probe_all())


def _planned(name: str, title: str, phase: int, responsibility: str, approval: bool = False) -> PlannedAgent:
    cls = type(f"Planned_{name}", (PlannedAgent,), {
        "name": name, "title": title, "phase": phase, "responsibility": responsibility,
        "requires_approval": approval})
    return cls()


_AGENTS: dict[str, Agent] = {a.name: a for a in [
    SystemHealthAgent(),
    ProfileIntelligenceAgent(),
    ResumeArchitectAgent(),
    QARiskAgent(),
    JobDiscoveryAgent(),
    JobMatchingAgent(),
    DuplicateDetectionAgent(),
    JobFreshnessAgent(),
    CompanyInvestigationAgent(),
    _planned("cover_letter", "Cover Letter Agent", 6, "Writes cover/motivation letters and application emails grounded in verified facts."),
    _planned("application", "Application Agent", 6, "Prepares application packages; submits only after explicit approval via permitted channels.", True),
    _planned("linkedin_recruiter", "LinkedIn Recruiter Opportunity Agent", 6, "Turns user-provided recruiter posts into opportunities; never invents recipients."),
    _planned("gmail_intelligence", "Gmail Intelligence Agent", 8, "Classifies recruiter emails, links them to applications, drafts replies (sending needs approval).", True),
    _planned("interview_prep", "Interview Preparation Agent", 9, "Activates on interview invitations; prepares questions/answers from the submitted resume."),
    _planned("career_development", "Career Development Agent", 9, "Finds skill gaps from real job-market evidence."),
    _planned("application_analytics", "Application Analytics Agent", 9, "Measures response/interview rates by resume version, source, title, industry."),
]}


def register_agent(agent: Agent) -> None:
    """Extension point (plugins, tests)."""
    _AGENTS[agent.name] = agent


def get_agent(name: str) -> Agent:
    if name not in _AGENTS:
        raise KeyError(f"unknown agent '{name}'")
    return _AGENTS[name]


def all_agents() -> list[Agent]:
    return list(_AGENTS.values())
