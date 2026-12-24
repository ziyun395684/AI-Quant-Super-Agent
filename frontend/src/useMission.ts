import { useEffect, useRef, useState } from 'react';
import { useConsole } from './consoleTransport';
import { missionIds, missionsPath, parseMission, type Mission } from './contract';

type Status = 'loading'|'ready'|'sync'|'offline'|'denied'|'unavailable'|'empty';

export function useMission() {
  const api = useConsole();
  const [ids, setIds] = useState<string[]>([]);
  const [selected, select] = useState('');
  const [version, reload] = useState(0);
  const [mission,setMission] = useState<Mission>();
  const [referenceSession, setReferenceSession] = useState<number>();
  const sessionCounter = useRef(0);
  const last = useRef<Mission | undefined>(undefined);
  const [status,setStatus] = useState<Status>('loading');

  useEffect(() => {
    let running = true, generation = 0, retries = 0;
    let socket: WebSocket | undefined, timer: number | undefined;
    let known = last.current;
    if (selected && known?.id !== selected) known = undefined;
    const stale = (seq: number) => !running || seq !== generation;
    const clear = () => {
      ++generation;
      if (running) setReferenceSession(undefined);
      clearTimeout(timer);
      socket?.close();
      socket = undefined;
    };
    const deny = () => {
      clear();
      last.current = undefined;
      setMission(undefined);
      setIds([]);
      setStatus('denied');
      running = false;
    };
    const retry = () => {
      clear();
      setStatus(navigator.onLine ? 'sync' : 'offline');
      if (!navigator.onLine) return;
      if (++retries > 5) {
        setMission(undefined);
        setStatus('unavailable');
        return;
      }
      timer = window.setTimeout(connect, 350 * retries);
    };
    async function connect() {
      if (!running) return;
      clear();
      if (!navigator.onLine) return retry();
      const seq = generation;
      try {
        const list = await api.request(missionsPath, {cache:'no-store',signal:AbortSignal.timeout(6000)});
        if (stale(seq)) return;
        if (list.status === 403) return deny();
        if (!list.ok) throw new Error();
        const registry = missionIds(await list.json());
        if (stale(seq)) return;
        setIds(registry);
        const mid = selected || registry[0];
        if (!mid || !registry.includes(mid)) {
          last.current = undefined;
          setMission(undefined);
          setStatus('empty');
          return;
        }
        if (known && known.id !== mid) {
          known = last.current = undefined;
          setMission(undefined);
        }
        const path = missionsPath + '/' + encodeURIComponent(mid);
        const ws = api.socket(path + '/events');
        socket = ws;
        // A new connection revalidates the optional archive even at the same revision.
        const session = ++sessionCounter.current;
        timer = window.setTimeout(retry, 8000);
        ws.onclose = event => {
          if (ws === socket && running) event.code === 1008 ? deny() : retry();
        };
        // Always re-read the full committed stream, even after a successful handshake.
        ws.onmessage = async () => {
          if (ws !== socket || !running) return;
          clearTimeout(timer);
          const ticket = ++generation;
          setStatus('sync');
          try {
            const res = await api.request(path,{cache:'no-store',signal:AbortSignal.timeout(6000)});
            if (stale(ticket)) return;
            if (res.status === 403) return deny();
            if (!res.ok) throw new Error();
            const next = parseMission(await res.json(), mid);
            if (stale(ticket)) return;
            if (known && (known.revision > next.revision || known.control.fence > next.control.fence ||
                known.events.some((e,i) => e.id !== next.events[i]?.id))) throw new Error();
            known = last.current = next;
            retries = 0;
            setMission(next);
            setReferenceSession(session);
            setStatus('ready');
          } catch {
            if (!stale(ticket)) retry();
          }
        };
      } catch {
        if (!stale(seq)) retry();
      }
    }
    setStatus('loading');
    if (!known) setMission(undefined);
    void connect();
    window.addEventListener('offline',retry);
    window.addEventListener('online',connect);
    return () => {
      running = false;
      clear();
      window.removeEventListener('offline',retry);
      window.removeEventListener('online',connect);
    };
  }, [api, selected,version]);
  return {mission,ids,select,status,referenceSession,refresh: () => reload(n => n+1)};
}
