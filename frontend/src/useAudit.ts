import { auditPath, parseAuditSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useAudit() {
  const { state, reload } = useCenterSnapshot('audit', auditPath, parseAuditSnapshot);
  return { audit: state, reload };
}
