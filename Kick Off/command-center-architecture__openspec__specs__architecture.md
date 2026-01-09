# Command Center Architecture Specification

**Version:** 1.0.0  
**Status:** Draft  
**Last Updated:** 2026-01-09

---

## 1. System Overview

Command Center is a multi-agent marketing automation platform that processes marketing tasks in 24-hour batch cycles. Agents work overnight; humans review in the morning.

```
┌─────────────────────────────────────────────────────────────────┐
│                        COMMAND CENTER                            │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐       │
│  │   Trigger    │───▶│   Agent      │───▶│   Agent      │       │
│  │   (Cron)     │    │   Runner     │    │   Outputs    │       │
│  └──────────────┘    └──────────────┘    └──────────────┘       │
│         │                   │                   │                │
│         │                   ▼                   ▼                │
│         │           ┌──────────────┐    ┌──────────────┐        │
│         │           │   LiteLLM    │    │   Supabase   │        │
│         │           │   Proxy      │    │   (Lake)     │        │
│         │           └──────────────┘    └──────────────┘        │
│         │                   │                   │                │
│         ▼                   ▼                   ▼                │
│  ┌──────────────────────────────────────────────────────┐       │
│  │                    Langfuse                           │       │
│  │            (Traces + Prompt Versions)                 │       │
│  └──────────────────────────────────────────────────────┘       │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 2. Data Architecture

### 2.1 Lake-First Storage Pattern

Agent outputs stored with flexible content + strict metadata:

```sql
CREATE TABLE agent_outputs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  
  -- STRICT METADATA (always required, indexed)
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  run_id UUID NOT NULL,
  trace_id TEXT NOT NULL,  -- W3C traceparent format
  agent_name TEXT NOT NULL,
  output_type TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  
  -- FLEXIBLE CONTENT (LLM-interpreted)
  content JSONB NOT NULL,
  content_summary TEXT,  -- Human-readable summary
  
  -- LINEAGE (debugging and replay)
  input_refs UUID[],  -- References to input agent_outputs
  prompt_ref TEXT,    -- Langfuse prompt name + version
  model_ref TEXT,     -- Model tier + exact model id
  
  -- COST TRACKING
  cost_usd DECIMAL(10,6),
  tokens_in INTEGER,
  tokens_out INTEGER,
  
  -- SEMANTIC SEARCH
  embedding VECTOR(1536)
);

-- Indexes
CREATE INDEX idx_agent_outputs_tenant ON agent_outputs(tenant_id);
CREATE INDEX idx_agent_outputs_run ON agent_outputs(run_id);
CREATE INDEX idx_agent_outputs_trace ON agent_outputs(trace_id);
CREATE INDEX idx_agent_outputs_agent ON agent_outputs(agent_name);
CREATE INDEX idx_agent_outputs_type ON agent_outputs(output_type);
```

### 2.2 Supporting Tables

```sql
-- Run tracking
CREATE TABLE runs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id),
  trace_id TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending',
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  budget_usd DECIMAL(10,2) NOT NULL,
  spent_usd DECIMAL(10,6) DEFAULT 0,
  error_message TEXT,
  metadata JSONB DEFAULT '{}'
);

-- Binary artifacts (images, PDFs)
CREATE TABLE artifacts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_output_id UUID REFERENCES agent_outputs(id),
  storage_path TEXT NOT NULL,  -- S3/Supabase Storage path
  mime_type TEXT NOT NULL,
  size_bytes INTEGER,
  metadata JSONB DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Human approvals
CREATE TABLE approvals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_output_id UUID REFERENCES agent_outputs(id),
  status TEXT NOT NULL DEFAULT 'pending',
  reviewer TEXT,
  notes TEXT,
  reviewed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT NOW()
);
```

### 2.3 LLM Interpreter Pattern

Agents consume outputs from other agents via an interpreter layer:

```python
async def interpret_for_agent(
    agent_name: str, 
    run_id: str,
    interpretation_prompt: str = None
) -> str:
    """
    Gathers outputs from a run and prepares context for a specific agent.
    The LLM transforms flexible JSONB into what this agent needs.
    """
    outputs = await supabase.table("agent_outputs") \
        .select("agent_name, output_type, content, content_summary") \
        .eq("run_id", run_id) \
        .execute()
    
    prompt = interpretation_prompt or f"""
    Prepare context for the {agent_name} agent.
    Extract only information relevant to {agent_name}'s task.
    Format for direct consumption - no preamble.
    """
    
    response = await claude.messages.create(
        model="claude-sonnet-4-20250514",
        system=prompt,
        messages=[{
            "role": "user", 
            "content": json.dumps(outputs.data)
        }]
    )
    
    return response.content[0].text
```

---

## 3. Agent Architecture

### 3.1 Agent Runtime (Claude Agent SDK)

Each agent follows the tool_use pattern:

```python
from anthropic import Anthropic
from anthropic.types import ToolUseBlock

class MarketingAgent:
    def __init__(
        self,
        name: str,
        model_tier: str = "sonnet",
        tools: list[dict] = None
    ):
        self.name = name
        self.model_tier = model_tier
        self.tools = tools or []
        self.client = Anthropic()
    
    async def run(
        self,
        task: str,
        context: str,
        run_id: str,
        trace_id: str
    ) -> AgentOutput:
        # Fetch prompt from Langfuse by label
        system_prompt = await langfuse.get_prompt(
            f"agents/{self.name}/system",
            label="production"
        )
        
        # Pin prompt version for this run
        prompt_ref = f"{system_prompt.name}@{system_prompt.version}"
        
        # Route to appropriate model
        model = self._get_model()
        
        # Execute agent loop
        messages = [{"role": "user", "content": f"{context}\n\nTask: {task}"}]
        
        while True:
            response = await self.client.messages.create(
                model=model,
                system=system_prompt.prompt,
                messages=messages,
                tools=self.tools,
                max_tokens=4096
            )
            
            # Handle tool calls
            if response.stop_reason == "tool_use":
                tool_results = await self._execute_tools(response)
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": tool_results})
                continue
            
            # Done - save output
            return await self._save_output(
                response=response,
                run_id=run_id,
                trace_id=trace_id,
                prompt_ref=prompt_ref
            )
    
    def _get_model(self) -> str:
        """Route to model based on tier."""
        models = {
            "haiku": "claude-3-5-haiku-20241022",
            "sonnet": "claude-sonnet-4-20250514",
            "opus": "claude-opus-4-20250514"
        }
        return models[self.model_tier]
```

### 3.2 Model Routing via LiteLLM

LiteLLM Proxy provides unified access to all models:

```yaml
# litellm_config.yaml
model_list:
  - model_name: claude-sonnet
    litellm_params:
      model: anthropic/claude-sonnet-4-20250514
      api_key: os.environ/ANTHROPIC_API_KEY
  
  - model_name: claude-haiku
    litellm_params:
      model: anthropic/claude-3-5-haiku-20241022
      api_key: os.environ/ANTHROPIC_API_KEY
  
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_key: os.environ/OPENAI_API_KEY
  
  - model_name: gemini-flash
    litellm_params:
      model: gemini/gemini-2.0-flash
      api_key: os.environ/GOOGLE_API_KEY

general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY

litellm_settings:
  callbacks: ["langfuse"]
```

For non-Claude models (e.g., Gemini for image generation), use separate Trigger.dev tasks that Claude agents call as tools.

### 3.3 Agent Catalog (Initial)

| Agent | Purpose | Model Tier | Key Tools |
|-------|---------|------------|-----------|
| **trend-scout** | Research trends, competitors | sonnet | web_search, fetch_url |
| **content-strategist** | Plan content calendar | sonnet | read_analytics, calendar_api |
| **copywriter** | Generate marketing copy | sonnet | brand_guidelines, tone_checker |
| **image-director** | Direct image generation | haiku | image_gen_api (Gemini) |
| **analytics-reporter** | Summarize performance | haiku | read_shopify, read_meta_ads |
| **approval-coordinator** | Route for human review | haiku | create_approval, notify_slack |

---

## 4. Orchestration

### 4.1 Trigger.dev for Long-Running Jobs

```typescript
// trigger/marketing-batch.ts
import { task, wait } from "@trigger.dev/sdk/v3";

export const dailyMarketingBatch = task({
  id: "daily-marketing-batch",
  run: async ({ tenantId, date }) => {
    const traceId = generateTraceId();
    const runId = await createRun(tenantId, traceId);
    
    // Phase 1: Research (parallel)
    const [trends, competitors, analytics] = await Promise.all([
      trendScout.triggerAndWait({ runId, traceId }),
      competitorAnalysis.triggerAndWait({ runId, traceId }),
      analyticsReport.triggerAndWait({ runId, traceId })
    ]);
    
    // Checkpoint - free compute during wait
    await wait.for({ minutes: 1 });
    
    // Phase 2: Strategy (depends on Phase 1)
    const strategy = await contentStrategist.triggerAndWait({
      runId,
      traceId,
      inputRefs: [trends.outputId, competitors.outputId, analytics.outputId]
    });
    
    // Phase 3: Content Creation (parallel)
    const contentTasks = strategy.contentPlan.map(item =>
      copywriter.triggerAndWait({
        runId,
        traceId,
        contentBrief: item,
        inputRefs: [strategy.outputId]
      })
    );
    
    const content = await Promise.all(contentTasks);
    
    // Phase 4: Human Review Queue
    await approvalCoordinator.triggerAndWait({
      runId,
      traceId,
      outputIds: content.map(c => c.outputId)
    });
    
    return { runId, traceId, status: "pending_review" };
  }
});
```

### 4.2 Checkpointing Pattern

Trigger.dev's CRIU checkpointing freezes container state at `await` points:

```typescript
// Long research task with checkpointing
export const deepResearch = task({
  id: "deep-research",
  run: async ({ topic, runId, traceId }) => {
    // Gather sources (may take 5-10 minutes)
    const sources = await gatherSources.triggerAndWait({ topic });
    
    // Checkpoint - container frozen, no charges
    await wait.for({ minutes: 30 });  // Let rate limits reset
    
    // Analyze each source
    const analyses = [];
    for (const source of sources.urls) {
      const analysis = await analyzeSource.triggerAndWait({ url: source });
      analyses.push(analysis);
      
      // Checkpoint between each analysis
      await wait.for({ seconds: 5 });
    }
    
    // Synthesize findings
    return await synthesize.triggerAndWait({ analyses, runId, traceId });
  }
});
```

---

## 5. Observability

### 5.1 Tracing (W3C Trace Context)

Every request carries trace context:

```python
import uuid

def generate_trace_id() -> str:
    """Generate W3C-compliant trace ID."""
    return uuid.uuid4().hex  # 32 hex chars

def create_traceparent(trace_id: str, span_id: str = None) -> str:
    """Create W3C traceparent header."""
    span_id = span_id or uuid.uuid4().hex[:16]
    return f"00-{trace_id}-{span_id}-01"

# Propagate in all calls
headers = {
    "traceparent": create_traceparent(trace_id)
}
```

### 5.2 Langfuse Integration

```python
from langfuse import Langfuse

langfuse = Langfuse()

# Create trace at run start
trace = langfuse.trace(
    id=trace_id,  # Deterministic from run
    name="daily-marketing-batch",
    metadata={"tenant_id": tenant_id, "run_id": run_id}
)

# Each agent creates a span
span = trace.span(
    name=f"agent/{agent_name}",
    input={"task": task, "context_summary": context[:500]},
    metadata={"model": model, "prompt_ref": prompt_ref}
)

# Log LLM call as generation
generation = span.generation(
    name="llm-call",
    model=model,
    input=messages,
    output=response.content,
    usage={
        "input": response.usage.input_tokens,
        "output": response.usage.output_tokens
    }
)

# Score outputs for quality tracking
langfuse.score(
    trace_id=trace_id,
    name="content_quality",
    value=0.8,  # From human review
    comment="Good tone, needs minor edits"
)
```

### 5.3 Prompt Management

```python
# Fetch prompt by name + label (never version number)
prompt = langfuse.get_prompt(
    name="agents/copywriter/system",
    label="production"  # or "staging", "tenant-bhm"
)

# Pin at run start
prompt_ref = f"{prompt.name}@{prompt.version}"

# Use compiled prompt
system = prompt.compile(
    brand_name="BHM Home",
    tone="premium, understated"
)
```

**Promotion workflow:**
1. Create new prompt version in Langfuse UI
2. Set label to "staging"
3. Test with staging traffic
4. Move "production" label to new version
5. Old version remains for rollback

---

## 6. Cost Control

### 6.1 Three-Layer Defense

```python
class CostController:
    def __init__(self, run_id: str, budget_usd: float):
        self.run_id = run_id
        self.budget_usd = budget_usd
        self.spent_usd = 0.0
    
    async def pre_flight_check(
        self,
        estimated_tokens: int,
        model: str
    ) -> bool:
        """Check if request would exceed budget."""
        estimated_cost = self._estimate_cost(estimated_tokens, model)
        
        if self.spent_usd + estimated_cost > self.budget_usd:
            raise BudgetExceededError(
                f"Request would exceed budget: "
                f"${self.spent_usd:.4f} + ${estimated_cost:.4f} > ${self.budget_usd}"
            )
        
        return True
    
    async def record_spend(self, cost_usd: float):
        """Record actual spend after request."""
        self.spent_usd += cost_usd
        
        # Soft alert at 80%
        if self.spent_usd > self.budget_usd * 0.8:
            await self._alert_budget_warning()
        
        # Update database
        await supabase.table("runs") \
            .update({"spent_usd": self.spent_usd}) \
            .eq("id", self.run_id) \
            .execute()
```

### 6.2 Model Routing for Cost

```python
def select_model(task_complexity: str, budget_remaining: float) -> str:
    """Route to cheapest appropriate model."""
    if budget_remaining < 0.10:
        return "haiku"  # Emergency fallback
    
    routing = {
        "simple": "haiku",      # Classification, extraction
        "standard": "sonnet",   # Analysis, generation
        "complex": "opus"       # Research, complex reasoning
    }
    
    return routing.get(task_complexity, "sonnet")
```

### 6.3 Batch API for 50% Savings

```python
# Collect non-urgent requests
batch_requests = []

for item in content_items:
    batch_requests.append({
        "custom_id": f"content-{item.id}",
        "params": {
            "model": "claude-sonnet-4-20250514",
            "messages": [{"role": "user", "content": item.brief}],
            "max_tokens": 2048
        }
    })

# Submit batch (results in ~24 hours, 50% cheaper)
batch = await anthropic.batches.create(requests=batch_requests)
```

---

## 7. Self-Healing Patterns

### 7.1 Retry with Exponential Backoff

```python
from tenacity import retry, wait_exponential, stop_after_attempt

@retry(
    wait=wait_exponential(multiplier=2, min=1, max=60),
    stop=stop_after_attempt(5),
    reraise=True
)
async def call_llm(messages: list, model: str) -> Response:
    return await client.messages.create(
        model=model,
        messages=messages
    )
```

### 7.2 Circuit Breaker

```python
class CircuitBreaker:
    def __init__(self, failure_threshold: int = 5, reset_timeout: int = 60):
        self.failure_count = 0
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.state = "closed"  # closed, open, half-open
        self.last_failure_time = None
    
    async def call(self, func, *args, **kwargs):
        if self.state == "open":
            if time.time() - self.last_failure_time > self.reset_timeout:
                self.state = "half-open"
            else:
                raise CircuitOpenError("Circuit breaker is open")
        
        try:
            result = await func(*args, **kwargs)
            self._on_success()
            return result
        except Exception as e:
            self._on_failure()
            raise
    
    def _on_success(self):
        self.failure_count = 0
        self.state = "closed"
    
    def _on_failure(self):
        self.failure_count += 1
        self.last_failure_time = time.time()
        
        if self.failure_count >= self.failure_threshold:
            self.state = "open"
            # Alert on circuit open
            notify_slack(f"Circuit breaker opened after {self.failure_count} failures")
```

### 7.3 State Checkpointing

```python
async def checkpoint_state(run_id: str, checkpoint_data: dict):
    """Save checkpoint to Supabase for recovery."""
    await supabase.table("checkpoints").upsert({
        "run_id": run_id,
        "data": checkpoint_data,
        "updated_at": datetime.utcnow().isoformat()
    }).execute()

async def recover_from_checkpoint(run_id: str) -> dict:
    """Restore state from last checkpoint."""
    result = await supabase.table("checkpoints") \
        .select("data") \
        .eq("run_id", run_id) \
        .single() \
        .execute()
    
    return result.data["data"] if result.data else None
```

---

## 8. Multi-Tenant Design

### 8.1 Tenant Isolation

```sql
-- Row-level security
ALTER TABLE agent_outputs ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON agent_outputs
    USING (tenant_id = current_setting('app.tenant_id')::uuid);
```

### 8.2 Tenant-Specific Configuration

```python
class TenantConfig:
    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id
        self._config = None
    
    async def load(self):
        result = await supabase.table("tenant_configs") \
            .select("*") \
            .eq("tenant_id", self.tenant_id) \
            .single() \
            .execute()
        
        self._config = result.data
    
    @property
    def prompt_label(self) -> str:
        """Tenant-specific prompt label with fallback."""
        return self._config.get("prompt_label", "production")
    
    @property
    def budget_usd(self) -> float:
        return self._config.get("daily_budget_usd", 10.0)
    
    @property
    def model_tier(self) -> str:
        return self._config.get("model_tier", "sonnet")
```

---

## 9. Repository Structure

```
command-center/
├── packages/
│   ├── contracts/           # Shared Zod schemas
│   │   ├── src/
│   │   │   ├── agent-messages.ts
│   │   │   ├── run-config.ts
│   │   │   └── index.ts
│   │   └── AGENTS.md
│   │
│   ├── orchestrator/        # Trigger.dev tasks
│   │   ├── src/
│   │   │   ├── tasks/
│   │   │   └── index.ts
│   │   └── AGENTS.md
│   │
│   ├── agents/              # Python agent implementations
│   │   ├── trend_scout/
│   │   ├── copywriter/
│   │   ├── shared/
│   │   └── AGENTS.md
│   │
│   └── shared/              # Utilities
│       ├── src/
│       └── AGENTS.md
│
├── apps/
│   ├── api/                 # REST gateway
│   └── dashboard/           # Admin UI (later)
│
├── openspec/                # Spec-driven development
│   ├── project.md
│   ├── specs/
│   │   └── architecture.md  # This file
│   └── changes/
│
├── AGENTS.md                # Root AI instructions
├── CLAUDE.md                # Claude Code config
└── nx.json                  # Module boundaries
```

---

## 10. Implementation Phases

### Phase 1: Foundation (Week 1-2)
- [ ] Set up Nx monorepo with module boundaries
- [ ] Deploy LiteLLM Proxy
- [ ] Deploy Langfuse (self-hosted)
- [ ] Create Supabase schema
- [ ] Implement base Agent class
- [ ] Set up Trigger.dev project

### Phase 2: First Agent (Week 3-4)
- [ ] Implement trend-scout agent
- [ ] Create prompts in Langfuse
- [ ] Build cost controller
- [ ] Add tracing integration
- [ ] Test with BHM Home data

### Phase 3: Agent Fleet (Week 5-8)
- [ ] Implement remaining agents
- [ ] Build orchestration workflow
- [ ] Add circuit breakers
- [ ] Implement checkpointing
- [ ] Human approval flow

### Phase 4: Production (Week 9-12)
- [ ] Multi-tenant isolation
- [ ] Dashboard for Em
- [ ] Alerting and monitoring
- [ ] Documentation
- [ ] Launch with BHM Home

---

## Appendix A: Environment Variables

```bash
# Anthropic
ANTHROPIC_API_KEY=sk-ant-...

# LiteLLM
LITELLM_MASTER_KEY=sk-...
LITELLM_BASE_URL=http://localhost:4000

# Langfuse
LANGFUSE_PUBLIC_KEY=pk-...
LANGFUSE_SECRET_KEY=sk-...
LANGFUSE_HOST=https://langfuse.your-domain.com

# Supabase
SUPABASE_URL=https://xxx.supabase.co
SUPABASE_SERVICE_KEY=eyJ...

# Trigger.dev
TRIGGER_API_KEY=tr_...
TRIGGER_API_URL=https://api.trigger.dev

# OpenBao
OPENBAO_ADDR=https://vault.your-domain.com
OPENBAO_TOKEN=hvs.xxx
```

---

## Appendix B: Key Decisions Log

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Agent SDK | Claude Agent SDK | Official, best tool_use support |
| Orchestration | Trigger.dev | CRIU checkpointing, Realtime API |
| Model Gateway | LiteLLM | Only option for multi-provider unified API |
| Observability | Langfuse | Prompts + traces combined, self-hostable |
| Database | Supabase | pgvector + JSONB + RLS in one |
| Secrets | OpenBao | MPL-2.0 Vault fork |
| Storage Pattern | Lake-First | Flexibility for evolving schemas |
| SDD Tool | OpenSpec | Brownfield-friendly, lightweight |
| Planning Tool | BMAD Method | Deep planning for architecture decisions |
