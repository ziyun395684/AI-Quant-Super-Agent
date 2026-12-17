import { memoryPath, parseMemorySnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useMemory() {
  const { state, reload } = useCenterSnapshot('memory', memoryPath, parseMemorySnapshot);
  return { memory: state, reload };
}
