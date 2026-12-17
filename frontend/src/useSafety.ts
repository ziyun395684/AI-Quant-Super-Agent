import { safetyPath, parseSafetySnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useSafety() {
  const { state, reload } = useCenterSnapshot('safety', safetyPath, parseSafetySnapshot);
  return { safety: state, reload };
}
