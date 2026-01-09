/**
 * Command Center - Agent Message Contracts
 * 
 * These schemas define the contracts between agents.
 * Changes here affect all agents - modify with care.
 */

import { z } from "zod";

// ============================================================================
// Core Types
// ============================================================================

export const TraceIdSchema = z.string().length(32).regex(/^[0-9a-f]+$/);
export const UuidSchema = z.string().uuid();

// ============================================================================
// Agent Output Schema
// ============================================================================

export const AgentOutputSchema = z.object({
  id: UuidSchema,
  tenantId: UuidSchema,
  runId: UuidSchema,
  traceId: TraceIdSchema,
  agentName: z.string().min(1),
  outputType: z.string().min(1),
  createdAt: z.string().datetime(),
  
  // Flexible content - interpreted by LLM
  content: z.record(z.unknown()),
  contentSummary: z.string().optional(),
  
  // Lineage
  inputRefs: z.array(UuidSchema).optional(),
  promptRef: z.string().optional(),  // "agents/copywriter/system@v3"
  modelRef: z.string().optional(),   // "sonnet:claude-sonnet-4-20250514"
  
  // Cost tracking
  costUsd: z.number().nonnegative().optional(),
  tokensIn: z.number().int().nonnegative().optional(),
  tokensOut: z.number().int().nonnegative().optional(),
});

export type AgentOutput = z.infer<typeof AgentOutputSchema>;

// ============================================================================
// Run Configuration
// ============================================================================

export const RunConfigSchema = z.object({
  tenantId: UuidSchema,
  traceId: TraceIdSchema,
  budgetUsd: z.number().positive(),
  modelTier: z.enum(["haiku", "sonnet", "opus"]).default("sonnet"),
  dryRun: z.boolean().default(false),
  metadata: z.record(z.unknown()).optional(),
});

export type RunConfig = z.infer<typeof RunConfigSchema>;

// ============================================================================
// Agent Task Messages
// ============================================================================

export const AgentTaskSchema = z.object({
  runId: UuidSchema,
  traceId: TraceIdSchema,
  agentName: z.string().min(1),
  task: z.string().min(1),
  inputRefs: z.array(UuidSchema).optional(),
  config: z.object({
    modelTier: z.enum(["haiku", "sonnet", "opus"]).optional(),
    maxTokens: z.number().int().positive().optional(),
    temperature: z.number().min(0).max(2).optional(),
  }).optional(),
});

export type AgentTask = z.infer<typeof AgentTaskSchema>;

// ============================================================================
// Specific Agent Output Types
// ============================================================================

// Trend Scout Output
export const TrendScoutOutputSchema = z.object({
  trends: z.array(z.object({
    topic: z.string(),
    relevance: z.number().min(0).max(1),
    source: z.string().url().optional(),
    summary: z.string(),
  })),
  competitors: z.array(z.object({
    name: z.string(),
    recentActivity: z.string(),
    relevantInsights: z.array(z.string()),
  })).optional(),
  recommendedActions: z.array(z.string()),
});

export type TrendScoutOutput = z.infer<typeof TrendScoutOutputSchema>;

// Content Strategy Output
export const ContentStrategyOutputSchema = z.object({
  contentPlan: z.array(z.object({
    contentType: z.enum(["blog", "social", "email", "ad"]),
    topic: z.string(),
    targetAudience: z.string(),
    keyMessages: z.array(z.string()),
    scheduledFor: z.string().datetime().optional(),
    priority: z.enum(["high", "medium", "low"]),
  })),
  rationale: z.string(),
});

export type ContentStrategyOutput = z.infer<typeof ContentStrategyOutputSchema>;

// Copywriter Output
export const CopywriterOutputSchema = z.object({
  contentType: z.string(),
  headline: z.string().optional(),
  body: z.string(),
  callToAction: z.string().optional(),
  variations: z.array(z.object({
    headline: z.string().optional(),
    body: z.string(),
  })).optional(),
  toneAnalysis: z.object({
    matchesBrand: z.boolean(),
    notes: z.string().optional(),
  }).optional(),
});

export type CopywriterOutput = z.infer<typeof CopywriterOutputSchema>;

// Approval Request
export const ApprovalRequestSchema = z.object({
  outputId: UuidSchema,
  agentName: z.string(),
  contentSummary: z.string(),
  urgency: z.enum(["low", "medium", "high"]),
  expiresAt: z.string().datetime().optional(),
});

export type ApprovalRequest = z.infer<typeof ApprovalRequestSchema>;

// ============================================================================
// Validation Helpers
// ============================================================================

export function validateAgentOutput(data: unknown): AgentOutput {
  return AgentOutputSchema.parse(data);
}

export function validateRunConfig(data: unknown): RunConfig {
  return RunConfigSchema.parse(data);
}

export function validateAgentTask(data: unknown): AgentTask {
  return AgentTaskSchema.parse(data);
}
