import { useCallback, useEffect, useRef, useState } from 'react';
import { ModelConfig } from './ModelConfigPanel';
import { message, type Session } from './workspaceApi';

type Result = {
  configuration: string;
  reasons: string[];
  state: string;
  real: string;
  authorized: boolean;
  fee_limit_minor: number;
  key_validity: string;
  version_record: boolean | null;
  revision: number | null;
};

const hints = new Map([
  ['KEY_MISSING', '请填写 API Key'],
  ['KEY_VERSION', '请重新录入 API Key 并保存'],
  ['PROVIDER', '请选择 DeepSeek'],
  ['MODEL', '请填写 deepseek-flash'],
  ['ENDPOINT', '请核对 DeepSeek 官方地址'],
  ['DISABLED', '请启用 A02'],
  ['TIMEOUT', '请将超时设为 30 秒以内'],
  ['STORE_UNAVAILABLE', '本机配置暂时不可用'],
  ['INVALID_LIMITS', '请核对超时与最大输出量'],
]);

function explain(value: Result) {
  if (!value || value.authorized !== false || value.fee_limit_minor !== 0
    || value.state !== 'WAIT_EXT' || value.real !== 'NOT_RUN'
    || value.key_validity !== 'UNVERIFIED' || !Array.isArray(value.reasons)) return;
  if (value.configuration === 'MATCH' && value.reasons.length === 0 && value.version_record === true
    && typeof value.revision === 'number' && Number.isSafeInteger(value.revision) && value.revision > 0) {
    return '本机配置与密钥版本一致（修订 ' + value.revision + '）。未验证密钥有效性，未授权真实调用。';
  }
  if (['NOT_FOUND', 'NOT_CONFIGURED'].includes(value.configuration)) {
    return '本人账号尚未保存 A02 配置。';
  }
  if (value.configuration === 'BLOCKED' && value.reasons.length) {
    const notes = value.reasons.map(code => hints.get(code) ?? '请核对配置');
    return '暂未通过。' + Array.from(new Set(notes)).join('，') + '。';
  }
}

export function WorkspaceModels({session}: {session: Session}) {
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const current = useRef<AbortController | null>(null);
  const clear = useCallback(() => {
    current.current?.abort();
    current.current = null;
    setNotice(''); setError(''); setBusy(false);
  }, []);
  useEffect(() => () => current.current?.abort(), []);
  const request = useCallback((path: string, init: RequestInit) => {
    clear();
    return session.request(path, init);
  }, [session, clear]);

  async function verify() {
    if (current.current) return;
    clear();
    const controller = new AbortController();
    current.current = controller;
    const {signal} = controller;
    setBusy(true);
    const timer = window.setTimeout(() => {
      if (!signal.aborted) {
        clear();
        setError('预检超时，请确认本机服务可用后再试。');
      }
    }, 10000);
    try {
      const result = await session.read<Result>('/flash-preflight', signal);
      if (signal.aborted) return;
      const description = explain(result);
      if (description) setNotice(description);
      else setError('预检结果无法核实，请重新读取配置。');
    } catch (reason) {
      if (!signal.aborted) setError(message(reason));
    } finally {
      window.clearTimeout(timer);
      if (!signal.aborted) { current.current = null; setBusy(false); }
    }
  }

  return <>
    <section className="panel flash-setup" aria-label="DeepSeek Flash 配置引导">
      <div className="bar">
        <h2>DeepSeek Flash · A02</h2>
        <button type="button" disabled={busy} onClick={() => void verify()}>
          {busy ? '正在本机预检…' : '预检已保存的 A02'}
        </button>
      </div>
      <p>展开 A02 的「配置」，选择 DeepSeek，核对地址 <code>https://api.deepseek.com</code> 和模型 <code>deepseek-flash</code>，超时不超过 30 秒。</p>
      <p>填写本人的 API Key，勾选「启用该角色模型」并保存。预检仅读取已保存的配置和密钥版本，不调用模型、不产生费用。</p>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
    <div onChangeCapture={clear}><ModelConfig request={request}/></div>
  </>;
}
