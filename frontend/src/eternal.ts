// Eternal-Gauntlet policy, answered by the backend (backend/decky_loader/eternal_policy.py).
// The defaults below are upstream behaviour, used until the backend answers or if it cannot.
import { useEffect, useState } from 'react';

export interface EternalPolicy {
  coreManagesUpdates: boolean;
  storeUrl: string | null;
  hideStore: boolean;
  quietDeveloper: boolean;
}

export const defaultEternalPolicy: EternalPolicy = {
  coreManagesUpdates: false,
  storeUrl: null,
  hideStore: false,
  quietDeveloper: false,
};

const fetchEternalPolicy = DeckyBackend.callable<[], Partial<EternalPolicy>>('eternal/get_policy');

let policyPromise: Promise<EternalPolicy> | null = null;
// The answer once the backend has given it: hooks start from it, so controls the policy hides never
// flash in on a first render. Kept only on success; a failed read is retried by the next caller.
let cachedPolicy: EternalPolicy | null = null;

export function getEternalPolicy(): Promise<EternalPolicy> {
  if (!policyPromise) {
    policyPromise = fetchEternalPolicy()
      .then((policy) => (cachedPolicy = { ...defaultEternalPolicy, ...policy }))
      .catch((e) => {
        console.error('Eternal: could not read the policy, using upstream defaults', e);
        policyPromise = null;
        return defaultEternalPolicy;
      });
  }
  return policyPromise;
}

export function useEternalPolicy(): EternalPolicy {
  const [policy, setPolicy] = useState<EternalPolicy>(() => cachedPolicy ?? defaultEternalPolicy);
  useEffect(() => {
    let active = true;
    getEternalPolicy().then((value) => active && setPolicy(value));
    return () => {
      active = false;
    };
  }, []);
  return policy;
}

// Failure report for Core Health (backend/decky_loader/eternal_failures.py). Fire and forget.
const reportFrontendFailureCall = DeckyBackend.callable<[plugin: string, error: string], void>(
  'eternal/report_frontend_failure',
);
const reportFrontendLoadedCall = DeckyBackend.callable<[plugin: string], void>('eternal/report_frontend_loaded');

export function reportFrontendFailure(plugin: string, error: unknown) {
  const text = error instanceof Error ? `${error.name}: ${error.message}\n${error.stack ?? ''}` : String(error);
  reportFrontendFailureCall(plugin, text).catch((e) => console.error('Eternal: could not report a failure', e));
}

export function reportFrontendLoaded(plugin: string) {
  reportFrontendLoadedCall(plugin).catch((e) => console.error('Eternal: could not clear a failure', e));
}
