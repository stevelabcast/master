# AGENTS.md - Command Center

Instructions for AI coding assistants working on this codebase.

---

## Project Context (source of truth)

Project overview, tech stack, workflow, and non-negotiable constraints live in:

- `command-center-architecture__openspec__project.md`

---

## Do

- Follow the non-negotiable constraints in `command-center-architecture__openspec__project.md`
- Use existing components from `/packages/shared` before creating new ones
- Run tests before committing changes (`npm test`, `pytest`)
- Use Zod schemas from `/packages/contracts` for all inter-agent messages
- Add cost tracking to all LLM calls

---

## Don't

- Break the non-negotiable constraints in `command-center-architecture__openspec__project.md`
- Modify files in `/packages/contracts` without explicit approval (breaking changes)
- Add npm packages or pip dependencies without discussion
- Change the database schema without a migration plan
- Hardcode API keys or secrets (use OpenBao)
- Create new agent types without updating the architecture spec
- Skip the cost controller pre-flight check

---

## Safety Boundaries

**Allowed without asking:**
- Reading files
- Running tests and linting
- Creating new files in feature branches
- Modifying agent prompts in Langfuse (staging label only)

**Ask first:**
- Modifying shared utilities in `/packages/shared`
- Changing Zod schemas in `/packages/contracts`
- Adding new dependencies
- Database schema changes

**Never:**
- Delete test files
- Modify production prompt labels in Langfuse
- Commit API keys or secrets
- Push directly to main branch

---

## Architecture Patterns

### Agent Output Storage
```python
# Always include lineage
await save_output(
    content=result,
    run_id=run_id,
    trace_id=trace_id,
    prompt_ref=prompt_ref,  # From Langfuse
    model_ref=model_ref,
    input_refs=input_refs   # Parent outputs
)
```

### LLM Calls
```python
# Always go through cost controller
await cost_controller.pre_flight_check(estimated_tokens, model)
response = await call_llm(messages, model)
await cost_controller.record_spend(response.usage.total_cost)
```

### Tracing
```python
# W3C trace context everywhere
trace_id = generate_trace_id()  # 32 hex chars
traceparent = f"00-{trace_id}-{span_id}-01"
```

---

## File Ownership

| Path | Owner | Notes |
|------|-------|-------|
| `/packages/contracts/**` | Architecture | Breaking changes need review |
| `/packages/agents/**` | Agent team | Follow agent patterns |
| `/packages/orchestrator/**` | Infra | Trigger.dev tasks |
| `/openspec/**` | Architecture | Spec-driven development |
| `/.github/**` | DevOps | CI/CD pipelines |

---

## Common Tasks

### Adding a New Agent
1. Create directory: `/packages/agents/{agent_name}/`
2. Copy structure from existing agent
3. Add prompts to Langfuse (staging label first)
4. Register in agent catalog
5. Add to orchestration workflow
6. Update architecture spec

### Modifying a Prompt
1. Create new version in Langfuse UI
2. Set label to "staging"
3. Test with staging traffic
4. Move "production" label to new version
5. Never edit production directly

### Adding a New Tool
1. Define tool schema in `/packages/contracts/src/tools/`
2. Implement tool in `/packages/agents/shared/tools/`
3. Register tool with relevant agents
4. Add tests for tool behavior
