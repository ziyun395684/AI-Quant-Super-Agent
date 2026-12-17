import { researchPath, parseResearchSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useResearch() {
  const { state, reload } = useCenterSnapshot('research', researchPath, parseResearchSnapshot);
  return { research: state, reload };
}
