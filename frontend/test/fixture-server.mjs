import { createServer } from 'node:http';
import { once } from 'node:events';
import { preview } from 'vite';
import { WebSocketServer } from 'ws';

// Test runner only: real loopback HTTP + WebSocket, synthetic payloads.
const state = { revision: 1, researchProjects: 0, activeExperiments: 0 };
let research = { revision: 1, protocols: [] };
let memory = { revision: 1, memories: [] };
let data = { revision: 1, snapshots: [] };
let assetData = { revision: 1, assets: [] };
let auditData = { revision: 1, reviews: [] };
let replayData = { revision: 1, accounts: [] };
let resourcesData = { revision: 1, accounts: [], circuits: [] };
let safetyData = { revision: 1, state: null, mode: null, audits: [] };
let evaluationData = { revision: 1, evaluations: [] };
const modelConfig = {
  format: 'aqs-role-model-config-v1',
  secretsProtection: 'file-permissions-0600',
  providers: [
    {
      id: 'custom', label: '自定义 OpenAI 兼容端点',
      baseUrl: 'https://api.example.test/v1', defaultModel: 'fixture-model',
      requiresApiKey: true, description: 'fixture provider',
    },
  ],
  agents: [
    {
      agentId: 'A02', agentName: 'Researcher', responsibility: '研究假设生成',
      workTypes: ['research'], configured: true, provider: 'custom',
      providerLabel: '自定义 OpenAI 兼容端点', baseUrl: 'https://api.example.test/v1',
      model: 'fixture-model', temperature: 0.2, maxTokens: 1024,
      timeoutSeconds: 30, enabled: true, apiKeyConfigured: true,
      apiKeyHint: '****4321', updatedAt: '2026-12-16T10:00:00Z',
      updatedBy: 'HUMAN-LOCAL', revision: 2,
    },
    {
      agentId: 'A03', agentName: 'Hypothesis Reviewer', responsibility: '假设审查',
      workTypes: ['review'], configured: false, provider: 'custom',
      providerLabel: '自定义 OpenAI 兼容端点', baseUrl: 'https://api.example.test/v1',
      model: 'fixture-model', temperature: 0.2, maxTokens: 1024,
      timeoutSeconds: 30, enabled: false, apiKeyConfigured: false,
      apiKeyHint: null, updatedAt: null, updatedBy: null, revision: 0,
    },
  ],
};
const modelAudits = {
  format: 'aqs-role-model-audit-v1',
  audits: Array.from({ length: 12 }, (_, index) => {
    const id = 12 - index;
    const action = ['updated', 'tested', 'invoked'][index % 3];
    const agentId = index % 2 === 0 ? 'A02' : 'A03';
    const createdAt = `2026-12-16T10:${String(59 - index).padStart(2, '0')}:00Z`;
    const detail = action === 'updated'
      ? { ok: true, provider: 'custom', model: 'fixture-model', enabled: true }
      : action === 'tested'
        ? { ok: true, provider: 'custom', model: 'fixture-model', statusCode: 200, latencyMs: 120 + index }
        : { ok: true, provider: 'custom', model: 'fixture-model', statusCode: 200, latencyMs: 450 + index, inputTokens: 100, outputTokens: 40 };
    return { auditId: id, agentId, action, actor: 'HUMAN-LOCAL', detail, createdAt };
  }),
};
let mode = 'empty';
let reads = 0;
const held = new Set();
const stream = new WebSocketServer({ noServer: true });
const chatStream = new WebSocketServer({ noServer: true });
const chatMessages = [];
let chatSequence = 0;

function pushChat(senderId, senderType, messageType, content, card = null) {
  chatSequence += 1;
  const createdAt = new Date().toISOString();
  const message = {
    message_id: `MSG-fixture-${chatSequence}`, room_id: 'QUANT-PUBLIC', sequence: chatSequence,
    sender_id: senderId, sender_type: senderType, message_type: messageType, topic_id: null,
    project_id: null, content, mentions: [], references: [], card, importance: 'normal',
    execution_status: null, model_call_id: null, created_at: createdAt,
  };
  chatMessages.push(message);
  const event = {
    event_id: `chat-event-${chatSequence}`, event_type: 'chat.message.posted',
    aggregate_id: 'chat-room:QUANT-PUBLIC', aggregate_version: chatSequence, created_at: createdAt,
    payload: {
      message_id: message.message_id, room_id: message.room_id, sequence: chatSequence,
      sender_id: senderId, sender_type: senderType, message_type: messageType, topic_id: null,
      project_id: null, mentions: [], references: [], importance: 'normal', created_at: createdAt,
    },
  };
  for (const connection of chatStream.clients) connection.send(JSON.stringify(event));
  return message;
}

function resetChat() {
  chatMessages.length = 0;
  chatSequence = 0;
}

function pushCenter(center, digest) {
  const message = JSON.stringify({ type: 'center.invalidated', center, digest });
  for (const connection of stream.clients) connection.send(message);
}

const routes = {
  empty() { mode = 'empty'; },
  deny() { mode = 'deny'; },
  broken() { mode = 'broken'; },
  brokenOnce() { mode = 'brokenOnce'; },
  lagOnce() { mode = 'lagOnce'; },
  lag() { mode = 'lag'; },
  brokenThenDeny() { mode = 'brokenThenDeny'; },
  malformed() { mode = 'malformed'; },
  delayed() { mode = 'delayed'; },
  disconnect() {
    state.revision++;
    state.researchProjects = 2;
    for (const connection of stream.clients) connection.terminate();
  },
  holdOnReconnect() {
    mode = 'hold';
    routes.disconnect();
  },
  release() {
    mode = 'empty';
    for (const response of held) response.end(JSON.stringify(state));
    held.clear();
  },
  staleOnReconnect() {
    state.revision = 0;
    for (const connection of stream.clients) connection.terminate();
  },
  update() {
    state.revision++;
    state.researchProjects = 4;
    const message = JSON.stringify({ type: 'overview.invalidated', revision: state.revision });
    for (const connection of stream.clients) {
      connection.send('invalid');
      connection.send(message);
      connection.send(message);
    }
  },
  revoke() {
    mode = 'deny';
    for (const connection of stream.clients) connection.close(4403);
    for (const connection of chatStream.clients) connection.close(4403);
  },
  chatReset() {
    resetChat();
  },
  chatMany() {
    resetChat();
    for (let index = 1; index <= 60; index += 1) {
      pushChat('A01', 'agent', 'text', `消息 ${index}`);
    }
  },
  chatReceive() {
    pushChat('A00', 'agent', 'task_card', '讨论结论已登记', {
      task_id: 'T-1', owner: 'A02', status: 'pending',
    });
  },
  researchPopulated() {
    research = {
      revision: 2,
      protocols: [
        {
          protocolId: 'SYNTH-LOCAL-PROTOCOL', frozenAt: '2026-01-05T00:00:00+00:00',
          attempts: [
            { attemptId: 'SYNTH-ATTEMPT-1', startedAt: '2026-01-05T00:01:00+00:00', outcome: 'COMPLETED' },
            { attemptId: 'SYNTH-ATTEMPT-2', startedAt: '2026-01-05T00:02:00+00:00', outcome: null },
          ],
        },
      ],
    };
  },
  memoryPopulated() {
    memory = {
      revision: 3,
      memories: [
        {
          memoryId: 'MEM-1', memoryType: 'WORK', ownerAgent: 'A01',
          content: '已验证共享记忆内容', createdAt: '2026-01-05T00:00:00+00:00',
          confidence: 0.8, status: 'VALID',
        },
      ],
    };
  },
  dataPopulated() {
    data = {
      revision: 4,
      snapshots: [
        {
          snapshotId: '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
          datasetVersion: 1, asOf: '2026-01-05T07:02:00.000000+00:00', pointCount: 3,
        },
      ],
    };
  },
  assetsPopulated() {
    assetData = {
      revision: 5,
      assets: [
        {
          assetId: 'SYNTH-ASSET-1', state: 'SYNTHETIC_REVIEWED',
          candidateDigest: 'a'.repeat(64), codeDigest: 'b'.repeat(64),
          reviewId: 'SYNTH-REVIEW-1', updatedAt: '2026-01-05T00:00:00+00:00',
        },
      ],
    };
  },
  auditPopulated() {
    auditData = {
      revision: 6,
      reviews: [
        {
          reviewId: 'SYNTH-REVIEW-1', candidateId: 'SYNTH-CANDIDATE-1',
          reviewerId: 'SYNTH-AUDITOR-1', decision: 'REJECT',
          hardFailures: ['LEAKAGE_CHECK_FAILED'], reasonCode: 'HARD_FAILURE',
          createdAt: '2026-01-05T00:00:00+00:00',
        },
      ],
    };
  },
  replayPopulated() {
    replayData = {
      revision: 7,
      accounts: [
        {
          accountId: 'SYNTH-ACC-1', initialCash: '100000', cash: '90200',
          realizedPnl: '200', fills: [
            {
              fillId: 'SYNTH-FILL-1', instrument: 'SYN_A', side: 'BUY',
              quantity: 2, price: '10', fee: '0.02',
            },
          ],
        },
      ],
    };
  },
  resourcesPopulated() {
    resourcesData = {
      revision: 8,
      accounts: [
        {
          tier: 'task', scopeKey: 'TASK-1', limitCents: 500, spentCents: 120,
          reservedCents: 30, version: 2,
        },
      ],
      circuits: [
        { tier: 'project', scopeKey: 'PROJ-1', openedAt: '2026-01-05T00:00:00+00:00' },
      ],
    };
  },
  safetyPopulated() {
    safetyData = {
      revision: 9,
      state: {
        status: 'STOPPED', fencingToken: 3, updatedAt: '2026-01-05T00:00:00+00:00',
        actor: 'operator-1', reason: 'manual stop',
      },
      mode: {
        mode: 'GUIDED', scope: 'global', revision: 2, updatedAt: '2026-01-05T00:00:00+00:00',
      },
      audits: [
        {
          auditId: 'AUDIT-1', operation: 'STOP', fencingToken: 3, actor: 'operator-1',
          reason: 'manual stop', createdAt: '2026-01-05T00:00:00+00:00',
        },
      ],
    };
  },
  safetySilentChange() {
    safetyData = {
      ...safetyData,
      revision: safetyData.revision + 1,
      state: {
        status: 'RUNNING', fencingToken: 4, updatedAt: '2026-01-05 00:01:00',
        actor: 'operator-2', reason: 'resumed',
      },
    };
  },
  safetyChanged() {
    pushCenter('safety', 'safety-digest-2');
  },
  foreignCenterEvent() {
    pushCenter('memory', 'memory-digest-foreign');
  },
  safetyFailure() {
    mode = 'broken';
    pushCenter('safety', 'safety-digest-error');
  },
  centerRevoke() {
    mode = 'deny';
    for (const connection of stream.clients) connection.close(4403);
    for (const connection of chatStream.clients) connection.close(4403);
  },
  evaluationPopulated() {
    evaluationData = {
      revision: 10,
      evaluations: [
        {
          rank: 1, protocolId: 'SYNTH-LOCAL-PROTOCOL', attemptId: 'SYNTH-LOCAL-ATTEMPT',
          evidenceDigest: 'a'.repeat(64), datasetVersion: 1, totalReturn: 0.2,
          maxDrawdown: 0.05, totalFees: 200, pointCount: 4,
          start: '2026-01-05T07:00:00+00:00', end: '2026-01-08T07:00:00+00:00',
        },
      ],
    };
  },
  reset() {
    routes.release();
    resetChat();
    reads = 0;
    research = { revision: 1, protocols: [] };
    memory = { revision: 1, memories: [] };
    data = { revision: 1, snapshots: [] };
    assetData = { revision: 1, assets: [] };
    auditData = { revision: 1, reviews: [] };
    replayData = { revision: 1, accounts: [] };
    resourcesData = { revision: 1, accounts: [], circuits: [] };
    safetyData = { revision: 1, state: null, mode: null, audits: [] };
    evaluationData = { revision: 1, evaluations: [] };
    Object.assign(state, { revision: 1, researchProjects: 0, activeExperiments: 0 });
  },
};
const server = createServer(async (request, response) => {
  response.setHeader('Content-Type', 'application/json');
  response.setHeader('Cache-Control', 'no-store');
  const url = new URL(request.url ?? '/', 'http://fixture');
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/overview') {
    reads++;
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (['broken', 'brokenOnce', 'brokenThenDeny'].includes(mode)) {
      if (mode === 'brokenOnce') mode = 'empty';
      else if (mode === 'brokenThenDeny') mode = 'deny';
      response.writeHead(503).end('{}');
    } else if (mode === 'lag' || mode === 'lagOnce') {
      if (mode === 'lagOnce') mode = 'empty';
      response.end(JSON.stringify({ revision: state.revision - 1, researchProjects: 901, activeExperiments: 0 }));
    } else if (mode === 'malformed') response.end('{"researchProjects":"4"}');
    else if (mode === 'delayed') setTimeout(() => response.end(JSON.stringify(state)), 1250);
    else if (mode === 'hold') {
      held.add(response);
      response.once('close', () => held.delete(response));
    }
    else response.end(JSON.stringify(state));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/research') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"protocols":"2"}');
    else response.end(JSON.stringify(research));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/audit') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"reviews":"2"}');
    else response.end(JSON.stringify(auditData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/replay') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"accounts":"2"}');
    else response.end(JSON.stringify(replayData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/resources') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"accounts":"2"}');
    else response.end(JSON.stringify(resourcesData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/safety') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"audits":"2"}');
    else response.end(JSON.stringify(safetyData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/evaluation') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"evaluations":"2"}');
    else response.end(JSON.stringify(evaluationData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/assets') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"assets":"2"}');
    else response.end(JSON.stringify(assetData));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/data') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"snapshots":"2"}');
    else response.end(JSON.stringify(data));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/memory') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"memories":"2"}');
    else response.end(JSON.stringify(memory));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/model-config') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"agents":"2"}');
    else response.end(JSON.stringify(modelConfig));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/v1/dashboard/model-config/audits') {
    if (mode === 'deny') response.writeHead(403).end('{}');
    else if (mode === 'broken') response.writeHead(503).end('{}');
    else if (mode === 'malformed') response.end('{"audits":"2"}');
    else {
      const limit = Math.min(100, Math.max(1, Number(url.searchParams.get('limit') ?? '20') || 20));
      const offset = Math.max(0, Number(url.searchParams.get('offset') ?? '0') || 0);
      response.end(JSON.stringify({
        format: modelAudits.format,
        total: modelAudits.audits.length,
        limit,
        offset,
        audits: modelAudits.audits.slice(offset, offset + limit),
      }));
    }
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/chat/room') {
    response.end(JSON.stringify({ room_id: 'QUANT-PUBLIC', name: 'AI 量化研发公共群聊' }));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/chat/members') {
    response.end(JSON.stringify({ members: [
      { member_id: 'HUMAN-LOCAL', sender_type: 'human', display_name: '本地用户' },
      { member_id: 'A00', sender_type: 'agent', display_name: '总指挥' },
    ] }));
    return;
  }
  if (request.method === 'GET' && url.pathname === '/api/chat/messages') {
    const limit = Number(url.searchParams.get('limit') ?? '100');
    const after = url.searchParams.get('after_sequence');
    const before = url.searchParams.get('before_sequence');
    const latest = url.searchParams.get('latest') === 'true';
    let list = chatMessages.slice();
    if (after !== null) list = list.filter((item) => item.sequence > Number(after));
    if (before !== null) list = list.filter((item) => item.sequence < Number(before));
    if (latest) list = list.slice(-limit);
    else if (before !== null) list = list.slice(-limit);
    else list = list.slice(0, limit);
    response.end(JSON.stringify({ messages: list }));
    return;
  }
  if (request.method === 'POST' && url.pathname === '/api/chat/messages') {
    let body = '';
    for await (const chunk of request) body += chunk;
    try {
      const payload = JSON.parse(body);
      if (typeof payload.content !== 'string' || !payload.content.trim()) throw new Error('content');
      const message = pushChat('HUMAN-LOCAL', 'human', 'text', payload.content);
      response.end(JSON.stringify(message));
    } catch {
      response.writeHead(400).end(JSON.stringify({ detail: 'invalid message' }));
    }
    return;
  }
  if (request.headers['x-aqs-test'] === 'fixture-only') {
    const action = url.pathname.split('/').at(-1);
    if (request.method === 'POST' && action && Object.hasOwn(routes, action)) {
      routes[action]();
      response.end('{}');
      return;
    }
    if (request.method === 'GET' && action === 'stats') {
      response.end(JSON.stringify({ reads, connections: stream.clients.size, ...(held.size ? { held: held.size } : {}) }));
      return;
    }
  }
  response.writeHead(404).end('{}');
});
server.on('upgrade', (request, socket, head) => {
  if (request.url === '/api/v1/dashboard/events') {
    stream.handleUpgrade(request, socket, head, (connection) => {
      if (mode === 'deny') connection.close(4403);
    });
    return;
  }
  if (request.url === '/ws/events') {
    chatStream.handleUpgrade(request, socket, head, (connection) => {
      connection.send(JSON.stringify({
        event_type: 'chat.room.ready', aggregate_id: 'chat-room:QUANT-PUBLIC',
        aggregate_version: chatSequence, payload: { room_id: 'QUANT-PUBLIC' },
      }));
    });
    return;
  }
  socket.destroy();
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
await preview({ preview: {
  host: '127.0.0.1', port: 15684, strictPort: true,
  proxy: {
    '/api/v1/dashboard': { target: `http://127.0.0.1:${server.address().port}`, ws: true },
    '/api/chat': { target: `http://127.0.0.1:${server.address().port}` },
    '/ws/events': { target: `http://127.0.0.1:${server.address().port}`, ws: true },
  },
} });
