# Command Center - Marketing AI Automation Platform

## Overview

Multi-agent marketing automation platform for Labcast. First customer: BHM Home (premium teak furniture ecommerce). General-purpose platform designed for multi-tenant deployment.

**Team:** Steven (vibe coder, systems thinker, applied physics background) + Em (client relationships, design critic)

**Processing Model:** 24-hour batch cycles. Overnight processing, morning review.

**Core Requirements:**
- Self-healing (must recover from failures without manual intervention)
- Cost-controlled (hard budget limits per run)
- Model/prompt swappable (change without breaking things)
- Learning-friendly (scope will evolve during development)

---

## Tech Stack (Locked)

| Layer | Choice | Why |
|-------|--------|-----|
| **Agent Runtime** | Claude Agent SDK (Python) | Anthropic's official SDK, tool_use pattern |
| **Orchestration** | Trigger.dev v3 | CRIU checkpointing for long jobs, Realtime API |
| **Model Gateway** | LiteLLM Proxy | Unified API to ANY model, virtual keys, cost tracking |
| **Observability** | Langfuse (self-hosted) | Prompt versioning + tracing in one tool |
| **Database** | Supabase | pgvector for embeddings, JSONB for flexible content |
| **Secrets** | OpenBao | Vault fork, MPL-2.0, self-hostable |

---

## Architecture Pattern: Lake-First

**Core Insight:** "We have LLMs, why be so strict?"

- Store agent outputs loosely (JSONB)
- Strict metadata for traceability (tenant_id, run_id, trace_id, agent_name)
- Let downstream agents interpret outputs via LLM when consumed
- No breaking when schemas evolve

---

## Development Workflow

**Spec-Driven Development:** OpenSpec for day-to-day, BMAD Method for major architecture decisions

**AI Coordination:**
- AGENTS.md files in each domain directory
- Git worktrees for parallel AI assistant work
- Zod schemas at all agent boundaries

**Deployment:**
- Feature flags for all agent behavior changes
- Prompts versioned externally via Langfuse labels
- Contract tests before any deployment

---

## Non-Negotiable Constraints

1. **Every run gets a trace_id** - W3C traceparent format, propagated everywhere (**always include trace_id** - every operation needs tracing)
2. **Every agent output has lineage** - prompt_ref, model_ref, input_refs
3. **Budget controller runs pre-flight** - rejects requests exceeding limits (**cost controller is mandatory** - pre-flight check before every LLM call)
4. **Prompts fetched by label, never version number** - production label moves, code doesn't change
5. **No agent reads prompts from code** - external storage only (**never hardcode prompts** - all prompts come from Langfuse)
6. **Contracts are sacred** - changes to contracts (e.g. `/packages/contracts/`) require review

---

## Success Criteria

MVP is successful when:
- Em can review overnight marketing outputs each morning
- System recovers from API failures without intervention
- Cost stays under budget with no surprises
- Steven can modify agent behavior without breaking other agents
