import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  modelConfigPath, parseModelConfigSnapshot,
  type AgentModelConfig, type ModelConfigSnapshot, type ModelProviderPreset,
} from './contract';

type FormState = {
  provider: string;
  baseUrl: string;
  model: string;
  temperature: string;
  maxTokens: string;
  timeoutSeconds: string;
  enabled: boolean;
  apiKey: string;
  clearApiKey: boolean;
};

function draftFrom(agent: AgentModelConfig): FormState {
  return {
    provider: agent.provider,
    baseUrl: agent.baseUrl,
    model: agent.model,
    temperature: String(agent.temperature),
    maxTokens: String(agent.maxTokens),
    timeoutSeconds: String(agent.timeoutSeconds),
    enabled: agent.enabled,
    apiKey: '',
    clearApiKey: false,
  };
}

function passedOfflineCheck(value: unknown, agent: AgentModelConfig): boolean {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const r = value as Record<string, unknown>;
  return r.ok === true && r.mode === 'OFFLINE' && r.revision === agent.revision &&
    r.model === agent.model && r.modelSource === (agent.agentId === 'A02' ? 'TEST_TRANSPORT' : 'NONE') &&
    typeof r.message === 'string' && r.message.trim().length > 0 &&
    typeof r.testedAt === 'string' && Number.isFinite(Date.parse(r.testedAt)) &&
    (r.latencyMs === null || (typeof r.latencyMs === 'number' && Number.isSafeInteger(r.latencyMs) && r.latencyMs >= 0)) &&
    r.statusCode === null;
}

type WorkspaceRequest = (path: string, init: RequestInit) => Promise<Response>;

function AgentModelCard({ agent, providers, refreshing, onSaved, request }: {
  agent: AgentModelConfig; providers: ModelProviderPreset[]; refreshing: boolean; onSaved: () => void;
  request?: WorkspaceRequest;
}) {
  const [draft, setDraft] = useState<FormState>(() => draftFrom(agent));
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState<'save' | 'test' | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const generation = useRef(0);
  const active = useRef<AbortController | null>(null);

  function invalidate() {
    generation.current += 1;
    setNotice(null);
    setError(null);
  }

  useLayoutEffect(() => {
    invalidate();
    setDraft(draftFrom(agent));
    setStale(false);
  }, [agent]);

  useLayoutEffect(() => {
    if (refreshing) invalidate();
    return () => { active.current?.abort(); };
  }, [refreshing]);

  function edit(changes: Partial<FormState>) {
    invalidate();
    setDraft((previous) => ({ ...previous, ...changes }));
  }

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    edit({ [key]: value });
  };

  const provider = providers.find((item) => item.id === draft.provider);
  const saved = draftFrom(agent);
  const dirty = (Object.keys(saved) as (keyof FormState)[]).some((key) => draft[key] !== saved[key]);
  const ready = agent.configured && agent.enabled && agent.revision > 0 && /^A0[0-9]$/.test(agent.agentId);
  const canTest = ready && !dirty && !stale && !refreshing && busy === null;

  const routeChanged = agent.provider !== draft.provider || agent.baseUrl !== draft.baseUrl.trim();
  const newKey = draft.apiKey.trim() !== '';
  const missingKey = !newKey && (!agent.apiKeyConfigured || draft.clearApiKey);
  const keyIssue = routeChanged && agent.apiKeyConfigured && !draft.clearApiKey && !newKey
    ? '提供方或地址已更换，请明确清除旧密钥或输入新密钥。'
    : missingKey && draft.enabled && provider?.requiresApiKey
      ? '该提供方需要密钥。请停用角色后保存，或输入新密钥。' : null;

  async function save() {
    if (active.current || refreshing || keyIssue) return;
    const controller = new AbortController();
    active.current = controller;
    invalidate();
    setBusy('save');
    const body: Record<string, unknown> = {
      provider: draft.provider,
      base_url: draft.baseUrl,
      model: draft.model,
      temperature: Number(draft.temperature),
      max_tokens: Number(draft.maxTokens),
      timeout_seconds: Number(draft.timeoutSeconds),
      enabled: draft.enabled,
      ...(request ? {} : { actor: 'HUMAN-LOCAL' }),
    };
    if (draft.apiKey.trim() !== '') body.api_key = draft.apiKey.trim();
    if (draft.clearApiKey) body.clear_api_key = true;
    try {
      const response = await (request ?? fetch)(`${modelConfigPath}/${agent.agentId}`, {
        method: 'PUT', cache: 'no-store', redirect: 'error', signal: controller.signal,
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(body),
      });
      if (controller.signal.aborted) return;
      if (!response.ok) {
        setError(`保存失败（HTTP ${response.status}），请核对配置。`);
        return;
      }
      setStale(true);
      onSaved();
    } catch {
      if (!controller.signal.aborted) setError('保存失败，无法连接本地控制台服务。');
    } finally {
      active.current = null;
      setBusy(null);
    }
  }

  async function test() {
    if (!canTest || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    const version = generation.current;
    const current = () => version === generation.current && !controller.signal.aborted;
    setBusy('test'); setNotice(null); setError(null);
    const timer = window.setTimeout(() => {
      if (current()) setError('离线检查超时，未能确认结果。');
      controller.abort();
    }, 15000);
    try {
      const response = await (request ?? fetch)(`${modelConfigPath}/${agent.agentId}/test`, {
        method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
        credentials: 'omit', referrerPolicy: 'no-referrer',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ mode: 'OFFLINE', revision: agent.revision }),
      });
      if (!current()) return;
      if (response.status === 409) {
        setStale(true);
        setError('已保存的配置发生变化，请重新读取配置。');
        return;
      }
      if (!response.ok || response.headers.get('content-type')?.split(';')[0]?.trim() !== 'application/json') {
        setError('离线检查未完成，请核对配置和本地服务状态。');
        return;
      }
      const result: unknown = await response.json();
      if (!current()) return;
      if (!passedOfflineCheck(result, agent)) {
        setError('离线检查未通过，请重新读取配置并核对检查记录。');
        return;
      }
      const scope = agent.agentId === 'A02' ? '配置与合成回环' : '仅核对配置';
      setNotice(`离线检查通过 · ${scope} · 修订 ${agent.revision}。未验证密钥有效性和真实连通性。`);
    } catch {
      if (current()) setError('离线检查未完成，无法获取有效回执。');
    } finally {
      window.clearTimeout(timer);
      active.current = null;
      setBusy(null);
    }
  }

  const idPrefix = `model-${agent.agentId}`;
  const detailsId = `${idPrefix}-details`;

  return <article className={`model-card${expanded ? ' model-card-expanded' : ''}`}
    aria-labelledby={`${idPrefix}-title`}>
    <div className="model-card-top">
      <div>
        <h2 id={`${idPrefix}-title`}>{agent.agentId} · {agent.agentName}</h2>
        <p className="muted">{agent.responsibility}</p>
      </div>
      <div className="model-card-side">
        <div className="badges">
          <span className={`badge${agent.configured ? '' : ' warn'}`}>
            {agent.configured ? '已配置' : '未配置'}
          </span>
          <span className={`badge${agent.enabled ? ' ok' : ''}`}>
            {agent.enabled ? '已启用' : '已停用'}
          </span>
          <span className={`badge${agent.apiKeyConfigured ? ' ok' : ''}`}>
            {agent.apiKeyConfigured ? `密钥 ${agent.apiKeyHint ?? '已配置'}` : '无密钥'}
          </span>
        </div>
        <button type="button" className="model-toggle" aria-expanded={expanded}
          aria-controls={expanded ? detailsId : undefined}
          onClick={() => setExpanded((value) => !value)}>
          {expanded ? '收起' : '配置'}
        </button>
      </div>
    </div>
    <p className="muted model-roles">职责：{agent.workTypes.join('、')}</p>
    {!expanded && <p className="muted model-summary">
      {agent.configured
        ? `${agent.providerLabel} · 模型 ${agent.model} · ${agent.baseUrl}`
        : '尚未配置；点击“配置”填写提供方、Base URL、模型与密钥。'}
    </p>}
    {expanded && <div id={detailsId} className="model-details">
      <fieldset className="model-form" disabled={busy === 'save' || refreshing} aria-label="角色模型设置">
      <label htmlFor={`${idPrefix}-provider`}>提供方
        <select
          id={`${idPrefix}-provider`}
          value={draft.provider}
          onChange={(event) => {
            const nextId = event.target.value;
            const preset = providers.find((item) => item.id === nextId);
            edit({
              provider: nextId,
              baseUrl: preset?.baseUrl ?? draft.baseUrl,
              model: preset?.defaultModel ?? draft.model,
            });
          }}
        >
          {providers.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </label>
      <label htmlFor={`${idPrefix}-model`}>模型名称
        <input id={`${idPrefix}-model`} value={draft.model}
          onChange={(event) => update('model', event.target.value)} />
      </label>
      <label className="full" htmlFor={`${idPrefix}-base-url`}>API Base URL
        <input id={`${idPrefix}-base-url`} value={draft.baseUrl} spellCheck={false}
          onChange={(event) => update('baseUrl', event.target.value)} />
      </label>
      <label htmlFor={`${idPrefix}-temperature`}>温度 (0–2)
        <input id={`${idPrefix}-temperature`} type="number" min="0" max="2" step="0.1"
          value={draft.temperature}
          onChange={(event) => update('temperature', event.target.value)} />
      </label>
      <label htmlFor={`${idPrefix}-max-tokens`}>最大输出 Token
        <input id={`${idPrefix}-max-tokens`} type="number" min="1" max="200000" step="1"
          value={draft.maxTokens}
          onChange={(event) => update('maxTokens', event.target.value)} />
      </label>
      <label htmlFor={`${idPrefix}-timeout`}>超时（秒，1–300）
        <input id={`${idPrefix}-timeout`} type="number" min="1" max="300" step="1"
          value={draft.timeoutSeconds}
          onChange={(event) => update('timeoutSeconds', event.target.value)} />
      </label>
      <label className="full" htmlFor={`${idPrefix}-api-key`}>API 密钥（仅本地加密保存）
        <input id={`${idPrefix}-api-key`} type="password" autoComplete="off" spellCheck={false}
          value={draft.apiKey} disabled={draft.clearApiKey}
          placeholder={routeChanged && agent.apiKeyConfigured ? '更换提供方或地址后需重新确认密钥' : agent.apiKeyConfigured
            ? `已配置（${agent.apiKeyHint ?? '已配置'}），留空保持不变`
            : (provider?.requiresApiKey === false ? '该提供方不需要密钥' : '输入 API 密钥')}
          onChange={(event) => update('apiKey', event.target.value)} />
      </label>
      <label className="check">
        <input type="checkbox" checked={draft.enabled}
          onChange={(event) => update('enabled', event.target.checked)} />
        启用该角色模型
      </label>
      {agent.apiKeyConfigured && <label className="check">
        <input type="checkbox" checked={draft.clearApiKey} disabled={newKey}
          onChange={(event) => update('clearApiKey', event.target.checked)} />
        清除已保存的密钥
      </label>}
      </fieldset>
      {keyIssue && <p className="notice" role="status">{keyIssue}</p>}
      <div className="model-actions">
        <button type="button" onClick={save} disabled={busy !== null || refreshing || keyIssue !== null}>
          {busy === 'save' ? '正在保存…' : '保存配置'}
        </button>
        <button type="button" onClick={test} disabled={!canTest} aria-describedby={`${idPrefix}-scope`}>
          {busy === 'test' ? '正在检查…' : '测试连接'}
        </button>
        <span className="model-check-hint" id={`${idPrefix}-scope`}>
          仅离线检查{refreshing ? ' · 正在读取配置' : stale ? ' · 请重新读取配置'
            : dirty ? ' · 请先保存更改' : !ready ? ' · 请先启用并保存配置'
            : agent.agentId === 'A02' ? ' · 含 A02 合成回环' : ' · 仅核对已保存的配置'}
        </span>
      </div>
      {notice !== null && <p className="notice" role="status">{notice}</p>}
      {error !== null && <p role="alert">{error}</p>}
      <p className="muted model-meta">
        {agent.configured
          ? `修订 ${agent.revision} · 最近更新 ${agent.updatedAt ?? '未知'} · 操作人 ${agent.updatedBy ?? '未知'}`
          : '尚未保存配置；默认值不会调用任何模型。'}
      </p>
    </div>}
  </article>;
}


export function ModelConfig({ request }: { request?: WorkspaceRequest } = {}) {
  const [state, setState] = useState<
    | { kind: 'loading' }
    | { kind: 'ready'; snapshot: ModelConfigSnapshot }
    | { kind: 'error'; message: string }
  >({ kind: 'loading' });
  const [tick, setTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const refresh = () => {
    setRefreshing(true);
    setTick((value) => value + 1);
  };

  useEffect(() => {
    let disposed = false;
    const controller = new AbortController();
    (async () => {
      try {
        const response = await (request ?? fetch)(modelConfigPath, {
          signal: controller.signal, cache: 'no-store', redirect: 'error',
          headers: { Accept: 'application/json' },
        });
        if (disposed) return;
        if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
          throw new Error('Unavailable model config endpoint');
        }
        const snapshot = parseModelConfigSnapshot(await response.json());
        if (!disposed) setState({ kind: 'ready', snapshot });
      } catch {
        if (!disposed) {
          setState({ kind: 'error', message: '模型配置暂不可用，请检查本地服务后重试。' });
        }
      } finally {
        if (!disposed) setRefreshing(false);
      }
    })();
    return () => {
      disposed = true;
      controller.abort();
    };
  }, [tick, request]);

  return <section aria-labelledby="models-title">
    <div className="section-top"><div>
      <p className="eyebrow">ROLE MODEL CONFIG</p>
      <h1 id="models-title">模型配置</h1>
    </div><button type="button" onClick={refresh}
      disabled={state.kind === 'loading' || refreshing}>重新读取配置</button></div>
    <p className="notice">
      <b>当前仅做离线检查</b>。保存或启用配置不会调用真实模型。{request ? '密钥不回显' : '密钥只显示掩码'}，提供方和地址不变时，留空可保留原密钥。
      “测试连接”核对已保存的配置，A02 还会使用合成请求检查本机回环。未验证密钥有效性和真实连通性。
    </p>
    {state.kind === 'loading' && <p role="status">正在读取模型配置…</p>}
    {state.kind === 'error' && <p role="alert">{state.message}</p>}
    {state.kind === 'ready' && <>
      <p className="muted">密钥保护方式：{state.snapshot.secretsProtection} · 角色数：{state.snapshot.agents.length}</p>
      <div className="model-grid">
        {state.snapshot.agents.map((agent) => <AgentModelCard
          key={agent.agentId}
          agent={agent}
          request={request}
          providers={state.snapshot.providers}
          refreshing={refreshing}
          onSaved={refresh}
        />)}
      </div>
    </>}
  </section>;
}
