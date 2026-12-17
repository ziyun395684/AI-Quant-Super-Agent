import { evaluationPath, parseEvaluationSnapshot } from './contract';
import { useCenterSnapshot } from './useCenterSnapshot';

export function useEvaluation() {
  const { state, reload } = useCenterSnapshot('evaluation', evaluationPath, parseEvaluationSnapshot);
  return { evaluation: state, reload };
}
