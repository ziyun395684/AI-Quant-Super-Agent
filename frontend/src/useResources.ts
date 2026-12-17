import { resourcesPath, parseResourcesSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useResources() {
  const { state, reload } = useCenterSnapshot('resources', resourcesPath, parseResourcesSnapshot);
  return { resources: state, reload };
}
