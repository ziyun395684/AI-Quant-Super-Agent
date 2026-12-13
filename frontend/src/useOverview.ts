import { useEffect, useState } from 'react';
import { eventsPath, invalidatedRevision, overviewPath, parseSnapshot, type Snapshot } from './contract';

type Overview =
  | { kind: 'loading' | 'denied' | 'unavailable' }
  | { kind: 'ready'; snapshot: Snapshot };
type LoadResult = 'loaded' | 'transient' | 'failed';
const snapshotRetryDelays = [500, 1000] as const;

type Stream = 'idle' | 'connecting' | 'syncing' | 'open' | 'unsynced' | 'offline' | 'denied';

export function useOverview() {
  const [overview, setOverview] = useState<Overview>({ kind: 'loading' });
  const [stream, setStream] = useState<Stream>('idle');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let disposed = false;
    let halted = false;
    let socket: WebSocket | undefined;
    let request: AbortController | undefined;
    let retry: number | undefined;
    let refresh: number | undefined;
    let failures = 0;
    let latest = -1;
    let requestedRevision = -1;

    function cancelRequest() {
      const previous = request;
      request = undefined;
      previous?.abort();
    }

    function deny() {
      halted = true;
      socket?.close();
      window.clearTimeout(retry);
      window.clearTimeout(refresh);
      request?.abort();
      setOverview({ kind: 'denied' });
      setStream('denied');
    }

    async function load(): Promise<LoadResult> {
      request?.abort();
      const operation = new AbortController();
      request = operation;
      const timeout = window.setTimeout(() => operation.abort(), 5000);
      const current = () => !disposed && !halted && request === operation;
      try {
        const response = await fetch(overviewPath, {
          signal: operation.signal,
          cache: 'no-store',
          redirect: 'error',
          headers: { Accept: 'application/json' },
        });
        if (!current()) return 'failed';
        if (response.status === 401 || response.status === 403) {
          deny();
          return 'failed';
        }
        if ([502, 503, 504].includes(response.status)) {
          setOverview({ kind: 'unavailable' });
          return 'transient';
        }
        if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
          throw new Error('Unavailable dashboard endpoint');
        }
        const snapshot = parseSnapshot(await response.json());
        if (!current()) return 'failed';
        if (snapshot.revision < latest) {
          throw new Error('Regressed snapshot');
        }
        if (snapshot.revision < requestedRevision) {
          // A notice can arrive before the current projection is published.
          // Discard the response; use the same bounded retry as temporary HTTP failures.
          setOverview({ kind: 'unavailable' });
          return 'transient';
        }
        latest = snapshot.revision;
        setOverview({ kind: 'ready', snapshot });
        return 'loaded';
      } catch {
        if (current()) setOverview({ kind: 'unavailable' });
        return 'failed';
      } finally {
        window.clearTimeout(timeout);
      }
    }

    function connect() {
      if (disposed || halted) return;
      setStream('connecting');
      const endpoint = new URL(eventsPath, location.href);
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
      const transport = new WebSocket(endpoint);
      socket = transport;
      const current = () => !disposed && !halted && socket === transport;
      let synchronization = 0;
      async function synchronize(attemptIndex = 0) {
        if (!current() || transport.readyState !== WebSocket.OPEN) return;
        const generation = ++synchronization;
        const synchronized = await load();
        if (!current() || generation !== synchronization || transport.readyState !== WebSocket.OPEN) return;
        setStream(synchronized === 'loaded' ? 'open' : 'unsynced');
        const delay = snapshotRetryDelays[attemptIndex];
        if (synchronized === 'transient' && delay !== undefined) {
          refresh = window.setTimeout(() => void synchronize(attemptIndex + 1), delay);
        }
      }
      transport.onopen = () => {
        if (!current()) return;
        setStream('syncing');
        // Always refetch after reconnect: events might have been missed.
        window.clearTimeout(refresh);
        void synchronize();
      };
      transport.onmessage = ({ data }) => {
        if (!current()) return;
        const revision = invalidatedRevision(data);
        if (revision === undefined || revision <= Math.max(latest, requestedRevision)) return;
        requestedRevision = revision;
        failures = 0;
        window.clearTimeout(refresh);
        setStream('syncing');
        synchronization++;
        cancelRequest();
        refresh = window.setTimeout(() => void synchronize(), 100);
      };
      transport.onclose = ({ code }) => {
        if (!current()) return;
        if (code === 1008 || code === 4401 || code === 4403) {
          deny();
          return;
        }
        window.clearTimeout(refresh);
        cancelRequest();
        setStream('offline');
        const wait = Math.min(8000, 500 * 2 ** Math.min(failures++, 4));
        retry = window.setTimeout(connect, wait);
      };
    }

    setOverview({ kind: 'loading' });
    setStream('idle');
    void load().then((result) => { if (result === 'loaded') connect(); });
    return () => {
      disposed = true;
      window.clearTimeout(retry);
      window.clearTimeout(refresh);
      request?.abort();
      if (socket) {
        socket.onopen = socket.onmessage = socket.onclose = null;
        socket.close();
      }
    };
  }, [attempt]);

  return { overview, stream, reload: () => setAttempt((value) => value + 1) };
}
