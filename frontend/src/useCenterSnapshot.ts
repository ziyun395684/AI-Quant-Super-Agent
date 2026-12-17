import { useEffect, useRef, useState } from 'react';
import { centerInvalidation, eventsPath, type CenterId } from './contract';

type LoadState<T> =
  | { kind: 'loading' | 'denied' | 'unavailable' }
  | { kind: 'ready'; snapshot: T };

const retryDelays = [500, 1000, 2000, 4000, 8000] as const;

export function useCenterSnapshot<T>(center: CenterId, path: string, parse: (value: unknown) => T) {
  const [state, setState] = useState<LoadState<T>>({ kind: 'loading' });
  const [fetchTick, setFetchTick] = useState(0);
  const [reloadTick, setReloadTick] = useState(0);
  const halted = useRef(false);
  const socketRef = useRef<WebSocket | undefined>(undefined);

  useEffect(() => {
    let disposed = false;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    (async () => {
      try {
        const response = await fetch(path, {
          signal: controller.signal, cache: 'no-store', redirect: 'error',
          headers: { Accept: 'application/json' },
        });
        if (disposed) return;
        if (response.status === 401 || response.status === 403) {
          halted.current = true;
          socketRef.current?.close();
          setState({ kind: 'denied' });
          return;
        }
        if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
          throw new Error('Unavailable center endpoint');
        }
        const snapshot = parse(await response.json());
        if (!disposed) setState({ kind: 'ready', snapshot });
      } catch {
        if (!disposed) setState({ kind: 'unavailable' });
      } finally {
        window.clearTimeout(timeout);
      }
    })();
    return () => {
      disposed = true;
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [fetchTick, path, parse]);

  useEffect(() => {
    let disposed = false;
    let retry: number | undefined;
    let failures = 0;
    let latest = '';
    function connect() {
      if (disposed || halted.current) return;
      const endpoint = new URL(eventsPath, location.href);
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:';
      const transport = new WebSocket(endpoint);
      socketRef.current = transport;
      const current = () => !disposed && !halted.current && socketRef.current === transport;
      transport.onmessage = ({ data }) => {
        if (!current()) return;
        const notice = centerInvalidation(data);
        if (notice === undefined || notice.center !== center || notice.digest === latest) return;
        latest = notice.digest;
        failures = 0;
        setFetchTick((value) => value + 1);
      };
      transport.onclose = ({ code }) => {
        if (!current()) return;
        socketRef.current = undefined;
        if (code === 1008 || code === 4401 || code === 4403) {
          halted.current = true;
          setState({ kind: 'denied' });
          return;
        }
        const wait = retryDelays[Math.min(failures, retryDelays.length - 1)] ?? 8000;
        failures += 1;
        retry = window.setTimeout(connect, wait);
      };
    }
    if (typeof WebSocket !== 'undefined' && !halted.current) connect();
    return () => {
      disposed = true;
      window.clearTimeout(retry);
      const socket = socketRef.current;
      socketRef.current = undefined;
      if (socket) {
        socket.onmessage = socket.onclose = null;
        socket.close();
      }
    };
  }, [center, reloadTick]);

  return {
    state,
    reload: () => {
      halted.current = false;
      setState({ kind: 'loading' });
      setFetchTick((value) => value + 1);
      setReloadTick((value) => value + 1);
    },
  };
}
