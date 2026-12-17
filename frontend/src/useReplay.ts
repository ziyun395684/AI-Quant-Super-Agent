import { replayPath, parseReplaySnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useReplay() {
  const { state, reload } = useCenterSnapshot('replay', replayPath, parseReplaySnapshot);
  return { replay: state, reload };
}
