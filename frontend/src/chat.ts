import { consoleBase, workspaceBuild } from './contract';
import type { ConsoleRequest } from './consoleTransport';

const base = workspaceBuild ? consoleBase : '/api';
export const chatBase = base + '/chat';
export const messagesPath = base + '/chat/messages';
export const chatEventsPath = (workspaceBuild ? consoleBase : '') + '/ws/events';

export interface ChatCardValue {
  [key: string]: string | number | boolean;
}

export interface ChatMessage {
  message_id: string;
  sequence: number;
  sender_id: string;
  sender_type: string;
  message_type: string;
  topic_id?: string;
  content: string;
  mentions: string[];
  card: ChatCardValue | null;
  created_at: string;
}

function text(value: unknown, name: string): string {
  if (typeof value !== 'string' || !value) throw new Error(`invalid ${name}`);
  return value;
}

function isCardValue(value: unknown): value is string | number | boolean {
  return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean';
}

export function parseMessage(value: unknown): ChatMessage {
  if (typeof value !== 'object' || value === null) throw new Error('invalid chat message');
  const raw = value as Record<string, unknown>;
  const sequence = raw.sequence;
  if (typeof sequence !== 'number' || !Number.isSafeInteger(sequence) || sequence < 1) {
    throw new Error('invalid chat sequence');
  }
  if (!Array.isArray(raw.mentions) || !raw.mentions.every((item) => typeof item === 'string')) {
    throw new Error('invalid chat mentions');
  }
  let card: ChatCardValue | null = null;
  if (raw.card !== null && raw.card !== undefined) {
    if (typeof raw.card !== 'object') throw new Error('invalid chat card');
    const entries = Object.entries(raw.card as Record<string, unknown>);
    if (!entries.length || !entries.every(([, item]) => isCardValue(item))) {
      throw new Error('invalid chat card');
    }
    card = Object.fromEntries(entries) as ChatCardValue;
  }
  return {
    message_id: text(raw.message_id, 'message id'),
    sequence,
    sender_id: text(raw.sender_id, 'sender'),
    sender_type: text(raw.sender_type, 'sender type'),
    message_type: text(raw.message_type, 'message type'),
    topic_id: typeof raw.topic_id === 'string' ? raw.topic_id : undefined,
    content: text(raw.content, 'content'),
    mentions: raw.mentions as string[],
    card,
    created_at: text(raw.created_at, 'created_at'),
  };
}

export function parseMessages(payload: unknown): ChatMessage[] {
  if (typeof payload !== 'object' || payload === null) throw new Error('invalid chat response');
  const list = (payload as { messages?: unknown }).messages;
  if (!Array.isArray(list)) throw new Error('invalid chat response');
  return list.map(parseMessage);
}

export interface PageRequest {
  latest?: boolean;
  before?: number;
  after?: number;
  limit?: number;
}

export async function readMessages(request: ConsoleRequest, signal: AbortSignal, page: PageRequest): Promise<ChatMessage[]> {
  const params = new URLSearchParams();
  params.set('limit', String(page.limit ?? 50));
  if (page.latest) params.set('latest', 'true');
  if (page.before !== undefined) params.set('before_sequence', String(page.before));
  if (page.after !== undefined) params.set('after_sequence', String(page.after));
  const response = await request(`${messagesPath}?${params}`, { signal });
  if (!response.ok) throw new Error(`chat read failed: ${response.status}`);
  return parseMessages(await response.json());
}

export async function postText(request: ConsoleRequest, content: string, topic?: string): Promise<ChatMessage> {
  const response = await request(messagesPath, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content, topic_id: topic || undefined }),
    signal: AbortSignal.timeout(20000),
  });
  if (!response.ok) throw new Error(`chat send failed: ${response.status}`);
  return parseMessage(await response.json());
}

export type ChatEvent = { kind: 'ready'; version: number } | { kind: 'message'; sequence: number };

export function parseChatEvent(raw: string): ChatEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof data !== 'object' || data === null) return null;
  const event = data as Record<string, unknown>;
  if (event.event_type === 'chat.room.ready' && typeof event.aggregate_version === 'number') {
    return { kind: 'ready', version: event.aggregate_version };
  }
  if (event.event_type === 'chat.message.posted') {
    const payload = event.payload as Record<string, unknown> | undefined;
    if (payload && typeof payload.sequence === 'number') {
      return { kind: 'message', sequence: payload.sequence };
    }
  }
  return null;
}
