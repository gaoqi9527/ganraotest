import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

export type ConfigTestPath = '/config' | '/config-cmw500';

type LockState = {
  active: boolean;
  source: ConfigTestPath | null;
  runId: string | null;
};

type ConfigTestLockContextValue = {
  lock: LockState;
  acquireLock: (source: ConfigTestPath, runId?: string) => void;
  releaseLock: (source: ConfigTestPath) => void;
};

const CONFIG_PATHS = new Set<string>(['/config', '/config-cmw500']);

export function isConfigTestPath(path: string): path is ConfigTestPath {
  return CONFIG_PATHS.has(path);
}

const ConfigTestLockContext = createContext<ConfigTestLockContextValue | null>(null);

export function ConfigTestLockProvider({ children }: { children: ReactNode }) {
  const [lock, setLock] = useState<LockState>({
    active: false,
    source: null,
    runId: null,
  });

  const acquireLock = useCallback((source: ConfigTestPath, runId?: string) => {
    setLock({ active: true, source, runId: runId ?? null });
  }, []);

  const releaseLock = useCallback((source: ConfigTestPath) => {
    setLock((prev) => (
      prev.source === source
        ? { active: false, source: null, runId: null }
        : prev
    ));
  }, []);

  const value = useMemo(
    () => ({ lock, acquireLock, releaseLock }),
    [lock, acquireLock, releaseLock],
  );

  return (
    <ConfigTestLockContext.Provider value={value}>
      {children}
    </ConfigTestLockContext.Provider>
  );
}

export function useConfigTestLock() {
  const context = useContext(ConfigTestLockContext);
  if (!context) {
    throw new Error('useConfigTestLock must be used within ConfigTestLockProvider');
  }
  return context;
}
