import { useEffect, useState } from 'react';

export type User = { id: string; username: string; admin: boolean };
export type Account = User & {
  strategies: number; versions: number; lastUpdate: string | null;
  requests: number | null; tokens: number | null; costMinor: number | null;
};
export type Notice = { notice: string; version: string };
export type Metrics = { returnPct: number | null; drawdownPct: number | null; sharpe: number | null };
export type Draft = Metrics & {
  title: string; code: string; factors: string; parameters: string;
  backtest: string; research: string; memory: string;
};
type Revision = { version: number; updatedAt: string; source: 'MANUAL' | 'SYNTHETIC' };
export type Summary = Revision & Metrics & { id: string; ownerId: string; username: string; title: string };
export type Detail = { strategy: Summary; versions: (Draft & Revision)[] };
export type RecordEntry = { actor: string; action: string; target: string; at: string };

const base = '/api/workspace';
function json(body: object): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

export function message(error: unknown) {
  return error instanceof RequestError ? error.message : '无法读取本机服务，请检查连接后重试。';
}
class RequestError extends Error {}

async function payload<T>(response: Response): Promise<T> {
  const error = ({
    400: '提交内容有误，请核对各字段和当前版本。',
    401: '账号或密码错误，或者登录已失效。',
    403: '当前账号没有此权限。',
    404: '记录不存在或不可访问。',
    409: '记录已更新或存在冲突，请重新读取后再操作。',
    413: '内容过长，请减少输入的字符。',
    422: '字段不符合要求，请检查后再提交。',
    429: '操作过于频繁，请稍后再试。',
  } as Record<number, string>)[response.status];
  if (!response.ok) throw new RequestError(error || '服务暂时不可用，请稍后重试。');
  if (!response.headers.get('content-type')?.startsWith('application/json')) {
    throw new RequestError('服务返回了无法识别的内容。');
  }
  return response.json();
}

function send(path: string, init: RequestInit) {
  if (!/^\/api\/(workspace|v1\/dashboard\/model-config)(\/|$)/.test(path)) {
    throw new RequestError('请求地址无效。');
  }
  return fetch(path, {
    ...init, cache: 'no-store', mode: 'same-origin', credentials: 'omit',
    referrerPolicy: 'same-origin', redirect: 'error',
  });
}

export async function getNotice(signal: AbortSignal) {
  const result = await payload<Notice>(await send(base + '/notice', { signal }));
  if (!result.notice?.trim() || !result.version?.trim()) throw new RequestError('未获取到注册告知。');
  return result;
}

export async function signIn(username: string, password: string, version?: string) {
  const action = version ? '/register' : '/login';
  const response = await send(base + action, json({
    username, password, ...(version ? { accepted: true, version } : {}),
  }));
  if (version && response.status === 409) {
    throw new RequestError('用户名不可用或告知已变更，请更换用户名或刷新后重试。');
  }
  const result = await payload<{token: string; user: User}>(response);
  if (!result.token || !result.user?.id || typeof result.user.admin !== 'boolean') {
    throw new RequestError('无法确认登录状态。');
  }
  return result;
}

// Every login gets its own closure. Invalidation from an old response cannot sign out a new user.
export class Session {
  readonly user: User;
  #token: string;
  #expire: (session: Session) => void;
  #streams = new Set<WebSocket>();

  constructor(data: {token: string; user: User}, expire: (session: Session) => void) {
    this.user = data.user;
    this.#token = data.token;
    this.#expire = expire;
  }

  #clear() {
    this.#token = '';
    for (const socket of this.#streams) socket.close();
    this.#streams.clear();
  }

  // Session credentials are sent only in the first frame of an allowed same-origin stream.
  socket = (path: string) => {
    if (!this.#token || !/^\/api\/workspace\/console\/(?:ws|dashboard|research\/missions\/[\w-]+)\/events$/.test(path)) {
      throw new RequestError('实时连接不可用。');
    }
    const url = new URL(path, location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    this.#streams.add(socket);
    socket.addEventListener('open', () => {
      if (!this.#token || !this.#streams.has(socket)) return socket.close();
      socket.send(JSON.stringify({token: this.#token}));
    }, {once:true});
    socket.addEventListener('close', event => {
      this.#streams.delete(socket);
      if (event.code === 4401 && this.#token) {
        this.#clear();
        this.#expire(this);
      }
    }, {once:true});
    return socket;
  };

  request = async (path: string, init: RequestInit = {}) => {
    if (!this.#token) throw new RequestError('请重新登录。');
    const headers = new Headers(init.headers);
    headers.set('Authorization', 'Bearer ' + this.#token);
    const response = await send(path, { ...init, headers });
    if (response.status === 401 && this.#token) {
      this.#clear();
      this.#expire(this);
    }
    return response;
  };

  async read<T>(path: string, signal: AbortSignal) {
    return payload<T>(await this.request(base + path, { signal }));
  }

  async write<T>(path: string, body: object, signal: AbortSignal) {
    return payload<T>(await this.request(base + path, { ...json(body), signal }));
  }

  async logout() {
    const pending = this.request(base + '/logout', { ...json({}), keepalive: true });
    this.#clear();
    return (await pending).ok;
  }
}

type Reading<T> = { key: string; data?: T; error?: string };
export function useReading<T>(session: Session, path: string) {
  const [tick, setTick] = useState(0);
  const key = path + ':' + tick;
  const [state, setState] = useState<Reading<T>>({ key });
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    session.read<T>(path, signal).then(data => {
      if (!signal.aborted) setState({ key, data });
    }).catch(error => {
      if (!signal.aborted) setState({ key, error: message(error) });
    });
    return () => controller.abort();
  }, [session, path, key]);
  return { ...(state.key === key ? state : {}), refresh: () => setTick(t => t + 1) };
}

export const displayTime = (iso: string | null) => iso
  ? new Date(iso).toLocaleString('zh-CN', { hour12: false }) : '—';
export const sourceName = (source: Summary['source']) =>
  source === 'MANUAL' ? '手动录入' : '合成研究';
export const metric = (value: number | null, percent = false) =>
  value == null ? '—' : value.toFixed(2) + (percent ? '%' : '');
