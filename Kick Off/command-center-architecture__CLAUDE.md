# CLAUDE.md - Claude Code Configuration

## Project: Command Center

Multi-agent marketing automation platform using Claude Agent SDK.

## Key Files

**Kick Off folder (this workspace):**
- `command-center-architecture__openspec__specs__architecture.md` - Main architecture specification (source of truth)
- `command-center-architecture__openspec__project.md` - Project context and constraints
- `command-center-architecture__packages__contracts__src__agent-messages.ts` - Zod schemas for inter-agent communication (example)
- `command-center-architecture__packages__agents__shared__base_agent.py` - Base agent implementation (example)

**Target repo layout (when materialized into a real repo):**
- `/openspec/specs/architecture.md` - Main architecture specification (source of truth)
- `/openspec/project.md` - Project context and constraints
- `/packages/contracts/` - Zod schemas for inter-agent communication
- `/packages/agents/` - Python agent implementations

## Development Workflow

This project uses **OpenSpec** for spec-driven development:

1. For changes, create proposals in `/openspec/changes/`
2. Review and iterate on proposals
3. Apply changes and archive

For major architecture decisions, use **BMAD Method** for deeper planning.

## Build Commands

```bash
# Install dependencies
npm install
pip install -r requirements.txt

# Run tests
npm test
pytest

# Start development
npm run dev

# Lint
npm run lint
ruff check .
```

## Critical Rules

Canonical rules live in `command-center-architecture__openspec__project.md` under **Non-Negotiable Constraints**.

## When In Doubt

- Check `command-center-architecture__openspec__specs__architecture.md` for the current design
- Follow patterns from existing agents
- Ask before modifying shared code
