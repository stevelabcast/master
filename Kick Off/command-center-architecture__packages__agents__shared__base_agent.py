"""
Command Center - Base Agent Implementation

All agents inherit from this base class which handles:
- Prompt fetching from Langfuse
- Cost tracking
- Tracing
- Output storage
"""

import json
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from anthropic import Anthropic
from langfuse import Langfuse
from supabase import create_client, Client


@dataclass
class AgentConfig:
    """Configuration for an agent."""
    name: str
    model_tier: str = "sonnet"
    max_tokens: int = 4096
    temperature: float = 0.7


@dataclass
class AgentContext:
    """Context passed to agent for a run."""
    run_id: str
    trace_id: str
    tenant_id: str
    budget_usd: float
    input_refs: list[str] = None
    
    def __post_init__(self):
        self.input_refs = self.input_refs or []


@dataclass
class AgentOutput:
    """Output from an agent run."""
    id: str
    content: dict
    content_summary: str
    cost_usd: float
    tokens_in: int
    tokens_out: int
    prompt_ref: str
    model_ref: str


class CostController:
    """Tracks and enforces budget limits."""
    
    def __init__(self, run_id: str, budget_usd: float, supabase: Client):
        self.run_id = run_id
        self.budget_usd = budget_usd
        self.spent_usd = 0.0
        self.supabase = supabase
    
    # Cost per 1K tokens (approximate)
    MODEL_COSTS = {
        "haiku": {"input": 0.00025, "output": 0.00125},
        "sonnet": {"input": 0.003, "output": 0.015},
        "opus": {"input": 0.015, "output": 0.075},
    }
    
    def estimate_cost(self, tokens: int, model_tier: str, is_output: bool = False) -> float:
        """Estimate cost for a request."""
        costs = self.MODEL_COSTS.get(model_tier, self.MODEL_COSTS["sonnet"])
        rate = costs["output"] if is_output else costs["input"]
        return (tokens / 1000) * rate
    
    def pre_flight_check(self, estimated_tokens: int, model_tier: str) -> bool:
        """Check if request would exceed budget."""
        # Estimate both input and output
        estimated_cost = (
            self.estimate_cost(estimated_tokens, model_tier, is_output=False) +
            self.estimate_cost(estimated_tokens * 2, model_tier, is_output=True)  # Assume 2x output
        )
        
        if self.spent_usd + estimated_cost > self.budget_usd:
            raise BudgetExceededError(
                f"Request would exceed budget: "
                f"${self.spent_usd:.4f} + ${estimated_cost:.4f} > ${self.budget_usd}"
            )
        
        return True
    
    def record_spend(self, tokens_in: int, tokens_out: int, model_tier: str) -> float:
        """Record actual spend after request."""
        cost = (
            self.estimate_cost(tokens_in, model_tier, is_output=False) +
            self.estimate_cost(tokens_out, model_tier, is_output=True)
        )
        
        self.spent_usd += cost
        
        # Update database
        self.supabase.table("runs").update({
            "spent_usd": self.spent_usd
        }).eq("id", self.run_id).execute()
        
        return cost


class BudgetExceededError(Exception):
    """Raised when a request would exceed the run budget."""
    pass


class BaseAgent(ABC):
    """
    Base class for all Command Center agents.
    
    Handles:
    - Prompt fetching from Langfuse
    - Model routing
    - Cost tracking
    - Tracing
    - Output storage
    """
    
    MODELS = {
        "haiku": "claude-3-5-haiku-20241022",
        "sonnet": "claude-sonnet-4-20250514",
        "opus": "claude-opus-4-20250514",
    }
    
    def __init__(self, config: AgentConfig):
        self.config = config
        self.anthropic = Anthropic()
        self.langfuse = Langfuse()
        self.supabase = create_client(
            supabase_url=os.environ["SUPABASE_URL"],
            supabase_key=os.environ["SUPABASE_SERVICE_KEY"]
        )
    
    @property
    def model(self) -> str:
        """Get the model ID for this agent's tier."""
        return self.MODELS[self.config.model_tier]
    
    async def run(self, task: str, context: AgentContext) -> AgentOutput:
        """
        Execute the agent with the given task and context.
        
        Args:
            task: The task description
            context: Run context including IDs and budget
            
        Returns:
            AgentOutput with the result and metadata
        """
        # Initialize cost controller
        cost_controller = CostController(
            run_id=context.run_id,
            budget_usd=context.budget_usd,
            supabase=self.supabase
        )
        
        # Fetch prompt from Langfuse
        prompt = self.langfuse.get_prompt(
            name=f"agents/{self.config.name}/system",
            label="production"
        )
        prompt_ref = f"{prompt.name}@{prompt.version}"
        
        # Get context from previous agent outputs
        agent_context = await self._get_input_context(context.input_refs)
        
        # Build messages
        messages = [{
            "role": "user",
            "content": f"{agent_context}\n\nTask: {task}"
        }]
        
        # Estimate tokens and check budget
        estimated_tokens = len(json.dumps(messages)) // 4  # Rough estimate
        cost_controller.pre_flight_check(estimated_tokens, self.config.model_tier)
        
        # Create Langfuse trace
        trace = self.langfuse.trace(
            id=context.trace_id,
            name=f"agent/{self.config.name}"
        )
        
        span = trace.span(
            name="agent-run",
            input={"task": task, "context_length": len(agent_context)},
            metadata={"model": self.model, "prompt_ref": prompt_ref}
        )
        
        # Execute agent loop
        tools = self._get_tools()
        result = await self._execute_loop(
            messages=messages,
            system=prompt.prompt,
            tools=tools,
            span=span
        )
        
        # Record cost
        cost = cost_controller.record_spend(
            tokens_in=result["usage"]["input_tokens"],
            tokens_out=result["usage"]["output_tokens"],
            model_tier=self.config.model_tier
        )
        
        # Parse and validate output
        content = self._parse_output(result["content"])
        content_summary = self._summarize_output(content)
        
        # Save to database
        output = await self._save_output(
            content=content,
            content_summary=content_summary,
            context=context,
            prompt_ref=prompt_ref,
            cost_usd=cost,
            tokens_in=result["usage"]["input_tokens"],
            tokens_out=result["usage"]["output_tokens"]
        )
        
        # Close span
        span.end(output={"summary": content_summary})
        
        return output
    
    async def _execute_loop(
        self,
        messages: list,
        system: str,
        tools: list,
        span: Any
    ) -> dict:
        """Execute the agent loop with tool calls."""
        while True:
            # Create generation in Langfuse
            generation = span.generation(
                name="llm-call",
                model=self.model,
                input=messages
            )
            
            response = self.anthropic.messages.create(
                model=self.model,
                system=system,
                messages=messages,
                tools=tools if tools else None,
                max_tokens=self.config.max_tokens,
                temperature=self.config.temperature
            )
            
            generation.end(
                output=response.content,
                usage={
                    "input": response.usage.input_tokens,
                    "output": response.usage.output_tokens
                }
            )
            
            # Check for tool use
            if response.stop_reason == "tool_use":
                tool_results = await self._execute_tools(response.content)
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": tool_results})
                continue
            
            # Done
            return {
                "content": response.content,
                "usage": {
                    "input_tokens": response.usage.input_tokens,
                    "output_tokens": response.usage.output_tokens
                }
            }
    
    async def _execute_tools(self, content: list) -> list:
        """Execute tool calls and return results."""
        results = []
        
        for block in content:
            if block.type == "tool_use":
                result = await self._call_tool(block.name, block.input)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result)
                })
        
        return results
    
    async def _get_input_context(self, input_refs: list[str]) -> str:
        """Get context from previous agent outputs."""
        if not input_refs:
            return ""
        
        outputs = self.supabase.table("agent_outputs") \
            .select("agent_name, output_type, content, content_summary") \
            .in_("id", input_refs) \
            .execute()
        
        if not outputs.data:
            return ""
        
        # Use LLM to interpret context for this agent
        context_prompt = f"""
        Prepare context for the {self.config.name} agent.
        Extract only information relevant to {self.config.name}'s task.
        Format for direct consumption - no preamble.
        
        Previous agent outputs:
        {json.dumps(outputs.data, indent=2)}
        """
        
        response = self.anthropic.messages.create(
            model=self.MODELS["haiku"],  # Use cheap model for interpretation
            messages=[{"role": "user", "content": context_prompt}],
            max_tokens=2000
        )
        
        return response.content[0].text
    
    async def _save_output(
        self,
        content: dict,
        content_summary: str,
        context: AgentContext,
        prompt_ref: str,
        cost_usd: float,
        tokens_in: int,
        tokens_out: int
    ) -> AgentOutput:
        """Save agent output to database."""
        output_id = str(uuid.uuid4())
        model_ref = f"{self.config.model_tier}:{self.model}"
        
        self.supabase.table("agent_outputs").insert({
            "id": output_id,
            "tenant_id": context.tenant_id,
            "run_id": context.run_id,
            "trace_id": context.trace_id,
            "agent_name": self.config.name,
            "output_type": self._get_output_type(),
            "content": content,
            "content_summary": content_summary,
            "input_refs": context.input_refs,
            "prompt_ref": prompt_ref,
            "model_ref": model_ref,
            "cost_usd": cost_usd,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "created_at": datetime.now(timezone.utc).isoformat()
        }).execute()
        
        return AgentOutput(
            id=output_id,
            content=content,
            content_summary=content_summary,
            cost_usd=cost_usd,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            prompt_ref=prompt_ref,
            model_ref=model_ref
        )
    
    @abstractmethod
    def _get_tools(self) -> list[dict]:
        """Get the tools available to this agent."""
        pass
    
    @abstractmethod
    def _get_output_type(self) -> str:
        """Get the output type identifier for this agent."""
        pass
    
    @abstractmethod
    def _parse_output(self, content: list) -> dict:
        """Parse LLM response into structured output."""
        pass
    
    @abstractmethod
    def _summarize_output(self, content: dict) -> str:
        """Generate a human-readable summary of the output."""
        pass
    
    @abstractmethod
    async def _call_tool(self, name: str, input: dict) -> Any:
        """Execute a tool call."""
        pass


# Import required for type hints
import os
