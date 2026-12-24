declare const __AQS_WORKSPACE__: boolean;
export const workspaceBuild = typeof __AQS_WORKSPACE__ !== 'undefined' && __AQS_WORKSPACE__;
export const consoleBase = workspaceBuild ? '/api/workspace/console' : '/api/v1';
export const overviewPath = consoleBase + '/dashboard/overview';
export const researchPath = consoleBase + '/dashboard/research';
export const memoryPath = consoleBase + '/dashboard/memory';
export const dataPath = consoleBase + '/dashboard/data';
export const assetsPath = consoleBase + '/dashboard/assets';
export const auditPath = consoleBase + '/dashboard/audit';
export const replayPath = consoleBase + '/dashboard/replay';
export const resourcesPath = consoleBase + '/dashboard/resources';
export const safetyPath = consoleBase + '/dashboard/safety';
export const evaluationPath = consoleBase + '/dashboard/evaluation';
export const eventsPath = consoleBase + '/dashboard/events';

export type Snapshot = { revision: number; researchProjects: number; activeExperiments: number };

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function counter(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

export function parseSnapshot(value: unknown): Snapshot {
  if (record(value) && counter(value.revision) && counter(value.researchProjects) &&
      counter(value.activeExperiments)) {
    const { revision, researchProjects, activeExperiments } = value;
    return { revision, researchProjects, activeExperiments };
  }
  throw new Error('Invalid dashboard response');
}

export type ResearchAttempt = { attemptId: string; startedAt: string; outcome: string | null };
export type ResearchProtocol = { protocolId: string; frozenAt: string; attempts: ResearchAttempt[] };
export type ResearchSnapshot = { revision: number; protocols: ResearchProtocol[] };

function text(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 256;
}

export function parseResearchSnapshot(value: unknown): ResearchSnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.protocols)) {
    throw new Error('Invalid research response');
  }
  const protocols = value.protocols.map((item) => {
    if (!record(item) || !text(item.protocolId) || !text(item.frozenAt) || !Array.isArray(item.attempts)) {
      throw new Error('Invalid research response');
    }
    const attempts = item.attempts.map((attempt) => {
      if (!record(attempt) || !text(attempt.attemptId) || !text(attempt.startedAt) ||
          !(attempt.outcome === null || text(attempt.outcome))) {
        throw new Error('Invalid research response');
      }
      return { attemptId: attempt.attemptId, startedAt: attempt.startedAt, outcome: attempt.outcome };
    });
    return { protocolId: item.protocolId, frozenAt: item.frozenAt, attempts };
  });
  return { revision: value.revision, protocols };
}

export type MemoryEntry = {
  memoryId: string; memoryType: string; ownerAgent: string; content: string;
  createdAt: string; confidence: number; status: string;
};
export type MemorySnapshot = { revision: number; memories: MemoryEntry[] };

export function parseMemorySnapshot(value: unknown): MemorySnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.memories)) {
    throw new Error('Invalid memory response');
  }
  const memories = value.memories.map((item) => {
    if (!record(item) || !text(item.memoryId) || !text(item.memoryType) ||
        !text(item.ownerAgent) || typeof item.content !== 'string' ||
        !text(item.createdAt) || typeof item.confidence !== 'number' ||
        !Number.isFinite(item.confidence) || !text(item.status)) {
      throw new Error('Invalid memory response');
    }
    return {
      memoryId: item.memoryId, memoryType: item.memoryType, ownerAgent: item.ownerAgent,
      content: item.content, createdAt: item.createdAt, confidence: item.confidence,
      status: item.status,
    };
  });
  return { revision: value.revision, memories };
}

export type DataSnapshotEntry = {
  snapshotId: string; datasetVersion: number; asOf: string; pointCount: number;
};
export type DataSnapshot = { revision: number; snapshots: DataSnapshotEntry[] };

export function parseDataSnapshot(value: unknown): DataSnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.snapshots)) {
    throw new Error('Invalid data response');
  }
  const snapshots = value.snapshots.map((item) => {
    if (!record(item) || !text(item.snapshotId) || !counter(item.datasetVersion) ||
        item.datasetVersion < 1 || !text(item.asOf) || !counter(item.pointCount)) {
      throw new Error('Invalid data response');
    }
    return {
      snapshotId: item.snapshotId, datasetVersion: item.datasetVersion,
      asOf: item.asOf, pointCount: item.pointCount,
    };
  });
  return { revision: value.revision, snapshots };
}

export type AssetEntry = {
  assetId: string; state: string; candidateDigest: string; codeDigest: string;
  reviewId: string | null; updatedAt: string;
};
export type AssetSnapshotData = { revision: number; assets: AssetEntry[] };

export function parseAssetSnapshot(value: unknown): AssetSnapshotData {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.assets)) {
    throw new Error('Invalid assets response');
  }
  const assets = value.assets.map((item) => {
    if (!record(item) || !text(item.assetId) || !text(item.state) ||
        !text(item.candidateDigest) || !text(item.codeDigest) ||
        !(item.reviewId === null || text(item.reviewId)) || !text(item.updatedAt)) {
      throw new Error('Invalid assets response');
    }
    return {
      assetId: item.assetId, state: item.state, candidateDigest: item.candidateDigest,
      codeDigest: item.codeDigest, reviewId: item.reviewId, updatedAt: item.updatedAt,
    };
  });
  return { revision: value.revision, assets };
}

export type AuditReview = {
  reviewId: string; candidateId: string; reviewerId: string; decision: string;
  hardFailures: string[]; reasonCode: string; createdAt: string;
};
export type AuditSnapshot = { revision: number; reviews: AuditReview[] };

export function parseAuditSnapshot(value: unknown): AuditSnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.reviews)) {
    throw new Error('Invalid audit response');
  }
  const reviews = value.reviews.map((item) => {
    if (!record(item) || !text(item.reviewId) || !text(item.candidateId) ||
        !text(item.reviewerId) || !text(item.decision) || !Array.isArray(item.hardFailures) ||
        !item.hardFailures.every(text) || !text(item.reasonCode) || !text(item.createdAt)) {
      throw new Error('Invalid audit response');
    }
    return {
      reviewId: item.reviewId, candidateId: item.candidateId, reviewerId: item.reviewerId,
      decision: item.decision, hardFailures: item.hardFailures,
      reasonCode: item.reasonCode, createdAt: item.createdAt,
    };
  });
  return { revision: value.revision, reviews };
}

export type ReplayFill = {
  fillId: string; instrument: string; side: string; quantity: number; price: string; fee: string;
};
export type ReplayAccount = {
  accountId: string; initialCash: string; cash: string; realizedPnl: string; fills: ReplayFill[];
};
export type ReplaySnapshot = { revision: number; accounts: ReplayAccount[] };

function money(value: unknown): value is string {
  return typeof value === 'string' && /^-?\d+(\.\d+)?$/.test(value);
}

export function parseReplaySnapshot(value: unknown): ReplaySnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.accounts)) {
    throw new Error('Invalid replay response');
  }
  const accounts = value.accounts.map((item) => {
    if (!record(item) || !text(item.accountId) || !money(item.initialCash) ||
        !money(item.cash) || !money(item.realizedPnl) || !Array.isArray(item.fills)) {
      throw new Error('Invalid replay response');
    }
    const fills = item.fills.map((fill) => {
      if (!record(fill) || !text(fill.fillId) || !text(fill.instrument) ||
          !text(fill.side) || !counter(fill.quantity) || !money(fill.price) || !money(fill.fee)) {
        throw new Error('Invalid replay response');
      }
      return {
        fillId: fill.fillId, instrument: fill.instrument, side: fill.side,
        quantity: fill.quantity, price: fill.price, fee: fill.fee,
      };
    });
    return {
      accountId: item.accountId, initialCash: item.initialCash, cash: item.cash,
      realizedPnl: item.realizedPnl, fills,
    };
  });
  return { revision: value.revision, accounts };
}

export type BudgetAccount = {
  tier: string; scopeKey: string; limitCents: number; spentCents: number;
  reservedCents: number; version: number;
};
export type BudgetCircuit = { tier: string; scopeKey: string; openedAt: string };
export type ResourcesSnapshot = {
  revision: number; accounts: BudgetAccount[]; circuits: BudgetCircuit[];
};

export function parseResourcesSnapshot(value: unknown): ResourcesSnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.accounts) ||
      !Array.isArray(value.circuits)) {
    throw new Error('Invalid resources response');
  }
  const accounts = value.accounts.map((item) => {
    if (!record(item) || !text(item.tier) || !text(item.scopeKey) ||
        !counter(item.limitCents) || !counter(item.spentCents) ||
        !counter(item.reservedCents) || !counter(item.version)) {
      throw new Error('Invalid resources response');
    }
    return {
      tier: item.tier, scopeKey: item.scopeKey, limitCents: item.limitCents,
      spentCents: item.spentCents, reservedCents: item.reservedCents, version: item.version,
    };
  });
  const circuits = value.circuits.map((item) => {
    if (!record(item) || !text(item.tier) || !text(item.scopeKey) || !text(item.openedAt)) {
      throw new Error('Invalid resources response');
    }
    return { tier: item.tier, scopeKey: item.scopeKey, openedAt: item.openedAt };
  });
  return { revision: value.revision, accounts, circuits };
}

export type SafetyState = {
  status: string; fencingToken: number; updatedAt: string; actor: string; reason: string;
};
export type SafetyMode = {
  mode: string; scope: string; revision: number; updatedAt: string;
};
export type SafetyAudit = {
  auditId: string; operation: string; fencingToken: number; actor: string;
  reason: string; createdAt: string;
};
export type SafetySnapshot = {
  revision: number; state: SafetyState | null; mode: SafetyMode | null; audits: SafetyAudit[];
};

export function parseSafetySnapshot(value: unknown): SafetySnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.audits)) {
    throw new Error('Invalid safety response');
  }
  let state: SafetyState | null = null;
  if (value.state !== null) {
    if (!record(value.state) || !text(value.state.status) || !counter(value.state.fencingToken) ||
        !text(value.state.updatedAt) || !text(value.state.actor) || typeof value.state.reason !== 'string') {
      throw new Error('Invalid safety response');
    }
    state = {
      status: value.state.status, fencingToken: value.state.fencingToken,
      updatedAt: value.state.updatedAt, actor: value.state.actor, reason: value.state.reason,
    };
  }
  let mode: SafetyMode | null = null;
  if (value.mode !== null) {
    if (!record(value.mode) || !text(value.mode.mode) || !text(value.mode.scope) ||
        !counter(value.mode.revision) || !text(value.mode.updatedAt)) {
      throw new Error('Invalid safety response');
    }
    mode = {
      mode: value.mode.mode, scope: value.mode.scope,
      revision: value.mode.revision, updatedAt: value.mode.updatedAt,
    };
  }
  const audits = value.audits.map((item) => {
    if (!record(item) || !text(item.auditId) || !text(item.operation) ||
        !counter(item.fencingToken) || !text(item.actor) || typeof item.reason !== 'string' ||
        !text(item.createdAt)) {
      throw new Error('Invalid safety response');
    }
    return {
      auditId: item.auditId, operation: item.operation, fencingToken: item.fencingToken,
      actor: item.actor, reason: item.reason, createdAt: item.createdAt,
    };
  });
  return { revision: value.revision, state, mode, audits };
}

export type EvaluationEntry = {
  rank: number; protocolId: string; attemptId: string; evidenceDigest: string;
  datasetVersion: number; totalReturn: number; maxDrawdown: number; totalFees: number;
  pointCount: number; start: string; end: string;
};
export type EvaluationSnapshot = { revision: number; evaluations: EvaluationEntry[] };

export function parseEvaluationSnapshot(value: unknown): EvaluationSnapshot {
  if (!record(value) || !counter(value.revision) || !Array.isArray(value.evaluations)) {
    throw new Error('Invalid evaluation response');
  }
  const evaluations = value.evaluations.map((item) => {
    if (!record(item) || !counter(item.rank) || item.rank < 1 || !text(item.protocolId) ||
        !text(item.attemptId) || !text(item.evidenceDigest) || !counter(item.datasetVersion) ||
        typeof item.totalReturn !== 'number' || !Number.isFinite(item.totalReturn) ||
        typeof item.maxDrawdown !== 'number' || !Number.isFinite(item.maxDrawdown) ||
        !counter(item.totalFees) || !counter(item.pointCount) || !text(item.start) || !text(item.end)) {
      throw new Error('Invalid evaluation response');
    }
    return {
      rank: item.rank, protocolId: item.protocolId, attemptId: item.attemptId,
      evidenceDigest: item.evidenceDigest, datasetVersion: item.datasetVersion,
      totalReturn: item.totalReturn, maxDrawdown: item.maxDrawdown, totalFees: item.totalFees,
      pointCount: item.pointCount, start: item.start, end: item.end,
    };
  });
  return { revision: value.revision, evaluations };
}

export function invalidatedRevision(data: unknown): number | undefined {
  if (typeof data !== 'string' || data.length > 256) return;
  try {
    const value: unknown = JSON.parse(data);
    if (record(value) && value.type === 'overview.invalidated' && counter(value.revision)) {
      return value.revision;
    }
  } catch { /* Invalid notifications cannot change the UI. */ }
}

export const centerIds = [
  'research', 'memory', 'data', 'assets', 'audit', 'replay', 'resources', 'safety', 'evaluation',
] as const;
export type CenterId = (typeof centerIds)[number];

export function centerInvalidation(data: unknown): { center: CenterId; digest: string } | undefined {
  if (typeof data !== 'string' || data.length > 256) return;
  try {
    const value: unknown = JSON.parse(data);
    if (record(value) && value.type === 'center.invalidated' &&
        typeof value.center === 'string' &&
        (centerIds as readonly string[]).includes(value.center) && text(value.digest)) {
      return { center: value.center as CenterId, digest: value.digest };
    }
  } catch { /* Invalid notifications cannot change the UI. */ }
}

export const modelConfigPath = '/api/v1/dashboard/model-config';

export type ModelProviderPreset = {
  id: string; label: string; baseUrl: string; defaultModel: string;
  requiresApiKey: boolean; description: string;
};
export type AgentModelConfig = {
  agentId: string; agentName: string; responsibility: string; workTypes: string[];
  configured: boolean; provider: string; providerLabel: string; baseUrl: string; model: string;
  temperature: number; maxTokens: number; timeoutSeconds: number; enabled: boolean;
  apiKeyConfigured: boolean; apiKeyHint: string | null;
  updatedAt: string | null; updatedBy: string | null; revision: number;
};
export type ModelConfigSnapshot = {
  format: string; agents: AgentModelConfig[]; providers: ModelProviderPreset[];
  secretsProtection: string;
};

export function parseModelConfigSnapshot(value: unknown): ModelConfigSnapshot {
  const fail = () => new Error('Invalid model config response');
  const optionalText = (item: unknown) => item === null || (typeof item === 'string' && item.length <= 256);
  const finite = (item: unknown): item is number =>
    typeof item === 'number' && Number.isFinite(item) && item >= 0;
  if (!record(value) || !text(value.format) || !text(value.secretsProtection) ||
      !Array.isArray(value.agents) || !Array.isArray(value.providers)) {
    throw fail();
  }
  const providers = value.providers.map((item) => {
    if (!record(item) || !text(item.id) || !text(item.label) ||
        typeof item.baseUrl !== 'string' || item.baseUrl.length > 512 ||
        typeof item.defaultModel !== 'string' || item.defaultModel.length > 256 ||
        typeof item.requiresApiKey !== 'boolean' || !text(item.description)) {
      throw fail();
    }
    return {
      id: item.id, label: item.label, baseUrl: item.baseUrl,
      defaultModel: item.defaultModel, requiresApiKey: item.requiresApiKey,
      description: item.description,
    };
  });
  const agents = value.agents.map((item) => {
    if (!record(item) || !text(item.agentId) || !text(item.agentName) ||
        !text(item.responsibility) || !Array.isArray(item.workTypes) ||
        !item.workTypes.every((entry) => text(entry)) ||
        typeof item.configured !== 'boolean' || !text(item.provider) ||
        !text(item.providerLabel) || typeof item.baseUrl !== 'string' ||
        item.baseUrl.length > 512 || typeof item.model !== 'string' ||
        item.model.length > 256 || !finite(item.temperature) || !finite(item.maxTokens) ||
        !finite(item.timeoutSeconds) || typeof item.enabled !== 'boolean' ||
        typeof item.apiKeyConfigured !== 'boolean' || !optionalText(item.apiKeyHint) ||
        !optionalText(item.updatedAt) || !optionalText(item.updatedBy) ||
        !counter(item.revision)) {
      throw fail();
    }
    return {
      agentId: item.agentId, agentName: item.agentName, responsibility: item.responsibility,
      workTypes: item.workTypes as string[], configured: item.configured,
      provider: item.provider, providerLabel: item.providerLabel, baseUrl: item.baseUrl,
      model: item.model, temperature: item.temperature, maxTokens: item.maxTokens,
      timeoutSeconds: item.timeoutSeconds, enabled: item.enabled,
      apiKeyConfigured: item.apiKeyConfigured, apiKeyHint: item.apiKeyHint as string | null,
      updatedAt: item.updatedAt as string | null, updatedBy: item.updatedBy as string | null,
      revision: item.revision,
    };
  });
  return {
    format: value.format, agents, providers, secretsProtection: value.secretsProtection,
  };
}

export const MODEL_AUDIT_PAGE_SIZE = 10;

export type ModelCallAudit = {
  auditId: number; agentId: string; action: string; actor: string;
  detail: Record<string, unknown>; createdAt: string;
};

export type ModelCallAuditPage = {
  items: ModelCallAudit[]; total: number; limit: number; offset: number;
};

export function modelAuditPath(offset = 0, limit = MODEL_AUDIT_PAGE_SIZE): string {
  const safeLimit = Number.isSafeInteger(limit) && limit >= 1 && limit <= 100
    ? limit : MODEL_AUDIT_PAGE_SIZE;
  const safeOffset = Number.isSafeInteger(offset) && offset > 0 ? offset : 0;
  return `${consoleBase}/dashboard/model-config/audits?limit=${safeLimit}&offset=${safeOffset}`;
}

export function parseModelAuditPage(value: unknown): ModelCallAuditPage {
  const fail = () => new Error('Invalid model audit response');
  if (!record(value) || !text(value.format) || !Array.isArray(value.audits)) throw fail();
  const total = value.total;
  const limit = value.limit;
  const offset = value.offset;
  if (!counter(total) || !counter(limit) || !counter(offset)) throw fail();
  if (limit < 1 || limit > 100) throw fail();
  const items = value.audits.map((item) => {
    if (!record(item) || !counter(item.auditId) || !text(item.agentId) || !text(item.action) ||
        !text(item.actor) || !record(item.detail) || !text(item.createdAt)) {
      throw fail();
    }
    return {
      auditId: item.auditId, agentId: item.agentId, action: item.action, actor: item.actor,
      detail: item.detail as Record<string, unknown>, createdAt: item.createdAt,
    };
  });
  return { items, total, limit, offset };
}

export const missionsPath = consoleBase + '/research/missions';
export const stockReferencePath = consoleBase + '/research/stock-reference';
export const missionActions = ['START','PAUSE','RESUME','STOP','APPROVE','REJECT'] as const;
export type MissionAction = typeof missionActions[number];
export type Mission = {
  id: string; version: string; revision: number; mode: 'GUIDED'|'AUTONOMOUS'|'APPROVAL';
  operator: boolean; actions: MissionAction[]; queued: boolean; pausing: boolean;
  state: string; reason: string; data: string; rounds: number; direction: string;
  mechanism: 'ARCHIVED'|'NOT_ARCHIVED'; run: 'MOCK'; market: 'SYNTHETIC';
  value: 'UNPROVEN'; qualification: 'INELIGIBLE'; decision: string|null;
  proposal: null|{ id: string; window: string; round: number; until: number };
  control: {status: string; fence: number; pending: string[]; mode: string; modeRevision: number};
  budget: {requests: number; requestLimit: number; compute: number; computeLimit: number;
    cost: number; deadline: number; roundLimit: number};
  events: {id: string; state: string; revision: number; reason: string; rounds: number}[];
  evidence: {round: number; digest: string; previous: string|null; source: string; cutoff: string;
    hypothesis: string|null; prediction: string|null; falsifier: string|null; key: string|null;
    decision: string|null; reason: string|null; result: string; attempt: string|null;
    protocol: string|null; ledger: string|null; benchmark: string}[];
};

export function missionIds(value: unknown): string[] {
  if (record(value) && Array.isArray(value.missions) &&
      value.missions.every(m => record(m) && text(m.id) && /^[a-zA-Z0-9_-]+$/.test(m.id))) {
    const ids = value.missions.map(m => m.id as string);
    if (new Set(ids).size === ids.length) return ids;
  }
  throw new Error('Invalid registry');
}

export function parseMission(v: unknown, id: string): Mission {
  const hash = (field: unknown) => text(field) && /^[a-f0-9]{64}$/.test(field);
  const strings = (...fields: unknown[]) => fields.every(f => typeof f === 'string' || f === null);
  if (record(v) && v.id === id && hash(v.version) && counter(v.revision) &&
      ['AUTONOMOUS','GUIDED','APPROVAL'].includes(String(v.mode)) && text(v.direction) &&
      [v.queued,v.pausing,v.operator].every(flag => typeof flag === 'boolean') &&
      text(v.state) && text(v.data) && typeof v.reason === 'string' && counter(v.rounds) &&
      v.mechanism === (v.rounds ? 'ARCHIVED' : 'NOT_ARCHIVED') && v.run === 'MOCK' &&
      v.market === 'SYNTHETIC' && v.value === 'UNPROVEN' && v.qualification === 'INELIGIBLE' &&
      strings(v.decision) && Array.isArray(v.actions) && v.actions.every(a => missionActions.includes(a)) &&
      (v.operator || !v.actions.length) && record(v.budget) && record(v.control) &&
      [v.budget.requests,v.budget.requestLimit,v.budget.compute,v.budget.computeLimit,v.budget.roundLimit,
       v.budget.deadline,v.control.fence,v.control.modeRevision].every(counter) && v.budget.cost === 0 &&
      text(v.control.mode) && text(v.control.status) && Array.isArray(v.control.pending) &&
      v.control.pending.every(text) && (v.control.status === 'RUNNING' || !v.actions.length) &&
      (v.proposal === null || (record(v.proposal) && hash(v.proposal.id) && hash(v.proposal.window) &&
        v.proposal.round === v.rounds + 1 && counter(v.proposal.until))) &&
      Array.isArray(v.events) && v.events.length === v.revision &&
      new Set(v.events.map(e => e?.id)).size === v.revision &&
      v.events.every((e,i) => record(e) && text(e.id) && e.revision === i+1 && text(e.state) &&
        counter(e.rounds) && typeof e.reason === 'string') &&
      Array.isArray(v.evidence) && v.evidence.length === v.rounds &&
      v.evidence.every((a,i,entries) => record(a) && a.round === i+1 && hash(a.digest) &&
        a.source === v.direction && text(a.cutoff) && text(a.result) && text(a.benchmark) &&
        a.previous === (i ? entries[i-1].digest : null) && strings(a.hypothesis,a.prediction,
          a.falsifier,a.key,a.attempt,a.decision,a.reason,a.protocol,a.ledger))) {
    return v as Mission;
  }
  throw new Error('Invalid Mission snapshot');
}
