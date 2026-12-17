import { assetsPath, parseAssetSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useAssets() {
  const { state, reload } = useCenterSnapshot('assets', assetsPath, parseAssetSnapshot);
  return { assets: state, reload };
}
