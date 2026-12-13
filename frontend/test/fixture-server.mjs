import { createServer } from 'node:http';
import { once } from 'node:events';
import { preview } from 'vite';
import { WebSocketServer } from 'ws';

// Test runner only: real loopback HTTP + WebSocket, synthetic payloads.
const state = { revision: 1, researchProjects: 0, activeExperiments: 0 };
let mode = 'empty';
let reads = 0;
const held = new Set();
const stream = new WebSocketServer({ noServer: true });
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
  },
  reset() {
    routes.release();
    reads = 0;
    Object.assign(state, { revision: 1, researchProjects: 0, activeExperiments: 0 });
  },
};
const server = createServer((request, response) => {
  response.setHeader('Content-Type', 'application/json');
  response.setHeader('Cache-Control', 'no-store');
  if (request.method === 'GET' && request.url === '/api/v1/dashboard/overview') {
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
  if (request.headers['x-aqs-test'] === 'fixture-only') {
    const action = request.url?.split('/').at(-1);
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
  if (request.url !== '/api/v1/dashboard/events') { socket.destroy(); return; }
  stream.handleUpgrade(request, socket, head, (connection) => {
    if (mode === 'deny') connection.close(4403);
  });
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
await preview({ preview: {
  host: '127.0.0.1', port: 15684, strictPort: true,
  proxy: { '/api/v1/dashboard': { target: `http://127.0.0.1:${server.address().port}`, ws: true } },
} });
