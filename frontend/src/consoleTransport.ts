import { createContext, useContext } from 'react';
import { workspaceBuild } from './contract';

export type ConsoleRequest = (path: string, init?: RequestInit) => Promise<Response>;
type Transport = { request: ConsoleRequest; socket: (path: string) => WebSocket };

// The single-user build retains its local transport. The account build requires a session.
export const ConsoleTransport = createContext<Transport | null>(workspaceBuild ? null : {
  request: (path, init) => fetch(path, init),
  socket: path => {
    const url = new URL(path, location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    return new WebSocket(url);
  },
});

export function useConsole() {
  const transport = useContext(ConsoleTransport);
  if (!transport) throw new Error('需要登录后使用研究台。');
  return transport;
}
