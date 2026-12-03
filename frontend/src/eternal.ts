// Eternal-Gauntlet policy, answered by the backend (backend/decky_loader/eternal_policy.py).
// The defaults below are upstream behaviour, used until the backend answers or if it cannot.
import { useEffect, useState } from 'react';

export interface EternalPolicy {
  coreManagesUpdates: boolean;
  storeUrl: string | null;
  hideStore: boolean;
}

export const defaultEternalPolicy: EternalPolicy = {
  coreManagesUpdates: false,
  storeUrl: null,
  hideStore: false,
};

const fetchEternalPolicy = DeckyBackend.callable<[], Partial<EternalPolicy>>('eternal/get_policy');

let policyPromise: Promise<EternalPolicy> | null = null;

export function getEternalPolicy(): Promise<EternalPolicy> {
  if (!policyPromise) {
    policyPromise = fetchEternalPolicy()
      .then((policy) => ({ ...defaultEternalPolicy, ...policy }))
      .catch((e) => {
        console.error('Eternal: could not read the policy, using upstream defaults', e);
        policyPromise = null;
        return defaultEternalPolicy;
      });
  }
  return policyPromise;
}

export function useEternalPolicy(): EternalPolicy {
  const [policy, setPolicy] = useState<EternalPolicy>(defaultEternalPolicy);
  useEffect(() => {
    let active = true;
    getEternalPolicy().then((value) => active && setPolicy(value));
    return () => {
      active = false;
    };
  }, []);
  return policy;
}
