import { useEffect, useState } from 'react';
import { useConsole } from './consoleTransport';
import {
  MODEL_AUDIT_PAGE_SIZE, modelAuditPath, parseModelAuditPage,
  type ModelCallAudit,
} from './contract';

function auditText(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function auditNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function auditSummary(entry: ModelCallAudit): string {
  const d = entry.detail;
  const ok = d.ok === true;
  if (entry.action === 'updated') {
    const enabled = d.enabled === true ? '启用' : '停用';
    return `提供方 ${auditText(d.provider) ?? '未知'} · 模型 ${auditText(d.model) ?? '未知'} · ${enabled}`;
  }
  const status = auditNumber(d.statusCode);
  const latency = auditNumber(d.latencyMs);
  if (entry.action === 'tested' && d.mode === 'OFFLINE') {
    const loopback = entry.agentId === 'A02' && d.modelSource === 'TEST_TRANSPORT';
    const configOnly = entry.agentId !== 'A02' && d.modelSource === 'NONE';
    const scope = loopback ? 'A02 合成回环' : configOnly ? '仅核对配置' : null;
    const validState = d.state === undefined || d.state === (loopback ? 'SETTLED' : 'CONFIG_ONLY');
    let outcome = '未通过';
    if (d.stale === true) outcome = '结果已过期';
    else if (d.state === 'UNKNOWN') outcome = '结果待核对';
    else if (d.state === 'DENIED' || d.state === 'BUSY') outcome = '未执行';
    else if (scope && validState && ok && status === null) outcome = '通过';
    else if (!scope || ok) outcome = '回执异常';
    return [
      scope, outcome,
      typeof d.revision === 'number' && Number.isSafeInteger(d.revision) && d.revision > 0 ? `修订 ${d.revision}` : null,
      latency !== null ? `${latency} ms` : null,
    ].filter(Boolean).join(' · ');
  }
  if (entry.action === 'tested') {
    return [
      ok ? '成功' : '失败',
      status !== null ? `HTTP ${status}` : null,
      latency !== null ? `${latency} ms` : null,
    ].filter((part): part is string => part !== null).join(' · ');
  }
  if (entry.action === 'invoked') {
    const provider = auditText(d.provider);
    const model = auditText(d.model);
    const inputTokens = auditNumber(d.inputTokens);
    const outputTokens = auditNumber(d.outputTokens);
    const reason = auditText(d.reason);
    return [
      ok ? '成功' : '失败',
      provider !== null && model !== null ? `${provider} / ${model}` : null,
      status !== null ? `HTTP ${status}` : null,
      latency !== null ? `${latency} ms` : null,
      inputTokens !== null && outputTokens !== null ? `${inputTokens}+${outputTokens} token` : null,
      reason !== null ? `原因 ${reason}` : null,
    ].filter((part): part is string => part !== null).join(' · ');
  }
  return ok ? '成功' : '记录';
}

export function ModelAudits() {
  const api = useConsole();
  const [audits, setAudits] = useState<
    | { kind: 'loading' }
    | { kind: 'ready'; items: ModelCallAudit[]; total: number; limit: number; offset: number }
    | { kind: 'error' }
  >({ kind: 'loading' });
  const [auditPage, setAuditPage] = useState(0);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let disposed = false;
    const controller = new AbortController();
    setAudits({ kind: 'loading' });
    (async () => {
      try {
        const response = await api.request(modelAuditPath(auditPage * MODEL_AUDIT_PAGE_SIZE, MODEL_AUDIT_PAGE_SIZE), {
          signal: controller.signal, cache: 'no-store', redirect: 'error',
          headers: { Accept: 'application/json' },
        });
        if (disposed) return;
        if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
          throw new Error('Unavailable model audit endpoint');
        }
        const page = parseModelAuditPage(await response.json());
        if (disposed) return;
        if (page.offset > 0 && page.items.length === 0 && page.offset >= page.total) {
          setAuditPage(Math.max(0, Math.ceil(page.total / page.limit) - 1));
          return;
        }
        setAudits({ kind: 'ready', ...page });
      } catch {
        if (!disposed) setAudits({ kind: 'error' });
      }
    })();
    return () => {
      disposed = true;
      controller.abort();
    };
  }, [api, tick, auditPage]);

  const auditPages = audits.kind === 'ready'
    ? Math.max(1, Math.ceil(audits.total / audits.limit)) : 1;

  return <section aria-labelledby="model-audits-title">
    <div className="section-top"><div>
      <p className="eyebrow">MODEL CALL AUDIT</p>
      <h1 id="model-audits-title">调用记录</h1>
    </div><button type="button" onClick={() => setTick((value) => value + 1)}
      disabled={audits.kind === 'loading'}>重新读取调用记录</button></div>
    <p className="notice">
      按时间倒序显示本机配置更新、离线检查和历史调用。离线检查不验证密钥或真实连通性。
      旧版连通测试保留原记录。
    </p>
    {audits.kind === 'loading' && <p role="status">正在读取调用记录…</p>}
    {audits.kind === 'error' && <p role="alert">调用记录暂不可用。</p>}
    {audits.kind === 'ready' && (audits.items.length === 0
      ? <p className="muted">暂无配置、检查或模型调用记录。</p>
      : <>
        <ul className="audit-list">{audits.items.map((entry) => <li key={entry.auditId}>
          <span className="badge">{entry.agentId}</span>
          <span>{entry.action === 'invoked' ? '调用'
            : entry.action === 'tested' ? (entry.detail.mode === 'OFFLINE' ? '离线检查' : '连通测试') : '配置更新'}</span>
          <span>{auditSummary(entry)}</span>
          <span className="muted">{entry.actor} · {entry.createdAt}</span>
        </li>)}</ul>
        <div className="audit-pager">
          <span className="muted">
            第 {auditPage + 1} / {auditPages} 页 · 共 {audits.total} 条
          </span>
          <div className="audit-pager-actions">
            <button type="button" onClick={() => setAuditPage((value) => Math.max(0, value - 1))}
              disabled={auditPage <= 0}>上一页</button>
            <button type="button" onClick={() => setAuditPage((value) => value + 1)}
              disabled={auditPage + 1 >= auditPages}>下一页</button>
          </div>
        </div>
      </>)}
  </section>;
}
