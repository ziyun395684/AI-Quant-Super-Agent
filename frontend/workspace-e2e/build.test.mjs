import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('independent workspace entry publishes local assets only', () => {
  const root = new URL('../dist-workspace/', import.meta.url);
  const html = readFileSync(new URL('workspace.html', root), 'utf-8');
  const assets = Array.from(html.matchAll(/(?:src|href)="(.+?)"/g), ([, path]) => path);
  assert.ok(assets.length >= 2);
  for (const asset of assets) {
    assert.match(asset, /^\/assets\/[\w.-]+\.(?:css|js)$/);
    const code = readFileSync(new URL(asset.slice(1), root), 'utf-8');
    if (!asset.endsWith('.js')) continue;
    for (const endpoint of ['/api/workspace', '/api/v1/dashboard/model-config', '/admin/strategies', '/admin/audit']) {
      assert.ok(code.includes(endpoint), endpoint);
    }
    for (const endpoint of ['/api/v1/dashboard/overview', '/api/v1/research/stock-reference']) {
      assert.ok(!code.includes(endpoint), endpoint);
    }
  }
});

test('workspace has an offline A02 preflight without privileged account controls', () => {
  const root = new URL('../dist-workspace/', import.meta.url);
  const html = readFileSync(new URL('workspace.html', root), 'utf-8');
  const entry = html.match(/src="\/(assets\/[\w.-]+\.js)"/)?.[1];
  assert.ok(entry);
  const code = readFileSync(new URL(entry, root), 'utf-8');
  for (const marker of ['/flash-preflight', 'deepseek-flash', 'version_record']) {
    assert.ok(code.includes(marker), marker);
  }
  assert.ok(!code.includes('/activate-admin'));
});

test('workspace usage routes cover personal, read-only admin and synthetic sample flows', () => {
  const root = new URL('../dist-workspace/', import.meta.url);
  const html = readFileSync(new URL('workspace.html', root), 'utf-8');
  const entry = html.match(/src="\/(assets\/[\w.-]+\.js)"/)?.[1];
  assert.ok(entry);
  const code = readFileSync(new URL(entry, root), 'utf-8');
  for (const marker of ['/usage/example', '/admin/accounts/', 'estimatedCny', 'unknownCalls',
    'unpricedCalls', 'cacheHitTokens', 'cacheMissTokens', 'priceVersion']) {
    assert.ok(code.includes(marker), marker);
  }
});
