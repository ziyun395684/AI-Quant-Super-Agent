export const overviewPath = '/api/v1/dashboard/overview';
export const eventsPath = '/api/v1/dashboard/events';

export type Snapshot = { revision: number; researchProjects: number; activeExperiments: number };

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function counter(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

export function parseSnapshot(value: unknown): Snapshot {
  if (record(value) && counter(value.revision) && counter(value.researchProjects) &&
      counter(value.activeExperiments)) {
    const { revision, researchProjects, activeExperiments } = value;
    return { revision, researchProjects, activeExperiments };
  }
  throw new Error('Invalid dashboard response');
}

export function invalidatedRevision(data: unknown): number | undefined {
  if (typeof data !== 'string' || data.length > 256) return;
  try {
    const value: unknown = JSON.parse(data);
    if (record(value) && value.type === 'overview.invalidated' && counter(value.revision)) {
      return value.revision;
    }
  } catch { /* Invalid notifications cannot change the UI. */ }
}
