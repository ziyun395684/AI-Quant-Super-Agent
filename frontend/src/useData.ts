import { dataPath, parseDataSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useData() {
  const { state, reload } = useCenterSnapshot('data', dataPath, parseDataSnapshot);
  return { data: state, reload };
}
