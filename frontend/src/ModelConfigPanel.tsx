import { useEffect, useState } from 'react';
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

type TestReply = {
  ok: boolean;
  latencyMs: number | null;
  statusCode: number | null;
  message: string;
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

function errorDetail(value: unknown): string | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  const detail = (value as { detail?: unknown }).detail;
  return typeof detail === 'string' ? detail : null;
}

function parseTestReply(value: unknown): TestReply | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
  const item = value as Record<string, unknown>;
  if (typeof item.ok !== 'boolean' || !(item.latencyMs === null || typeof item.latencyMs === 'number') ||
      !(item.statusCode === null || typeof item.statusCode === 'number') ||
      typeof item.message !== 'string') {
    return null;
  }
  return {
    ok: item.ok, latencyMs: item.latencyMs, statusCode: item.statusCode, message: item.message,
  };
}

function AgentModelCard({ agent, providers, onSaved }:
  { agent: AgentModelConfig; providers: ModelProviderPreset[]; onSaved: () => void }) {
  const [draft, setDraft] = useState<FormState>(() => draftFrom(agent));
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState<'save' | 'test' | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDraft(draftFrom(agent));
    setNotice(null);
    setError(null);
  }, [agent]);

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setDraft((previous) => ({ ...previous, [key]: value }));
  };

  const provider = providers.find((item) => item.id === draft.provider);

  async function save() {
    setBusy('save'); setNotice(null); setError(null);
    const body: Record<string, unknown> = {
      provider: draft.provider,
      base_url: draft.baseUrl,
      model: draft.model,
      temperature: Number(draft.temperature),
      max_tokens: Number(draft.maxTokens),
      timeout_seconds: Number(draft.timeoutSeconds),
      enabled: draft.enabled,
      actor: 'HUMAN-LOCAL',
    };
    if (draft.apiKey.trim() !== '') body.api_key = draft.apiKey.trim();
    if (draft.clearApiKey) body.clear_api_key = true;
    try {
      const response = await fetch(`${modelConfigPath}/${agent.agentId}`, {
        method: 'PUT', cache: 'no-store', redirect: 'error',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(body),
      });
      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        setError(`保存失败：${errorDetail(payload) ?? `HTTP ${response.status}`}`);
        return;
      }
      setNotice('配置已保存。');
      onSaved();
    } catch {
      setError('保存失败：无法连接本地控制台服务。');
    } finally {
      setBusy(null);
    }
  }

  async function test() {
    setBusy('test'); setNotice(null); setError(null);
    try {
      const response = await fetch(`${modelConfigPath}/${agent.agentId}/test`, {
        method: 'POST', cache: 'no-store', redirect: 'error',
        headers: { Accept: 'application/json' },
      });
      const payload: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        setError(`测试失败：${errorDetail(payload) ?? `HTTP ${response.status}`}`);
        return;
      }
      const reply = parseTestReply(payload);
      if (reply === null) {
        setError('测试失败：响应格式无效。');
        return;
      }
      const latency = reply.latencyMs === null ? '' : `，耗时 ${reply.latencyMs} ms`;
      if (reply.ok) {
        setNotice(`连接成功${latency}：${reply.message}`);
      } else {
        setError(`连接失败${latency}：${reply.message}`);
      }
    } catch {
      setError('测试失败：无法连接本地控制台服务。');
    } finally {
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
      <div className="model-form">
      <label htmlFor={`${idPrefix}-provider`}>提供方
        <select
          id={`${idPrefix}-provider`}
          value={draft.provider}
          onChange={(event) => {
            const nextId = event.target.value;
            const preset = providers.find((item) => item.id === nextId);
            setDraft((previous) => ({
              ...previous,
              provider: nextId,
              baseUrl: preset ? preset.baseUrl : previous.baseUrl,
              model: preset ? preset.defaultModel : previous.model,
            }));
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
          value={draft.apiKey}
          placeholder={agent.apiKeyConfigured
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
        <input type="checkbox" checked={draft.clearApiKey}
          onChange={(event) => update('clearApiKey', event.target.checked)} />
        清除已保存的密钥
      </label>}
    </div>
      <div className="model-actions">
        <button type="button" onClick={save} disabled={busy !== null}>
          {busy === 'save' ? '正在保存…' : '保存配置'}
        </button>
        <button type="button" onClick={test} disabled={busy !== null || !agent.configured}>
          {busy === 'test' ? '正在测试…' : '测试连接'}
        </button>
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


export function ModelConfig() {
  const [state, setState] = useState<
    | { kind: 'loading' }
    | { kind: 'ready'; snapshot: ModelConfigSnapshot }
    | { kind: 'error'; message: string }
  >({ kind: 'loading' });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let disposed = false;
    const controller = new AbortController();
    (async () => {
      try {
        const response = await fetch(modelConfigPath, {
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
      }
    })();
    return () => {
      disposed = true;
      controller.abort();
    };
  }, [tick]);

  return <section aria-labelledby="models-title">
    <div className="section-top"><div>
      <p className="eyebrow">ROLE MODEL CONFIG</p>
      <h1 id="models-title">模型配置</h1>
    </div><button type="button" onClick={() => setTick((value) => value + 1)}
      disabled={state.kind === 'loading'}>重新读取配置</button></div>
    <p className="notice">
      按 Agent 角色分别配置模型 API；API 密钥仅在本机加密保存，不入数据库、不进日志，页面只显示掩码。
      连通测试只发送一条最小请求，不参与任何研究结论。
      启用后，A02 假设生成与讨论参与角色发言会按各自配置调用模型：输出经严格 JSON 校验，假设生成失败会确定性回退本地模板，讨论发言失败则直接拒绝，调用审计不记录密钥或正文。
      配置、连通测试与模型调用记录见左侧“调用记录”页。
    </p>
    {state.kind === 'loading' && <p role="status">正在读取模型配置…</p>}
    {state.kind === 'error' && <p role="alert">{state.message}</p>}
    {state.kind === 'ready' && <>
      <p className="muted">密钥保护方式：{state.snapshot.secretsProtection} · 角色数：{state.snapshot.agents.length}</p>
      <div className="model-grid">
        {state.snapshot.agents.map((agent) => <AgentModelCard
          key={agent.agentId}
          agent={agent}
          providers={state.snapshot.providers}
          onSaved={() => setTick((value) => value + 1)}
        />)}
      </div>
    </>}
  </section>;
}
