import { useEffect } from 'react';
import { type ConfigTestPath, useConfigTestLock } from '../context/ConfigTestLockContext';

/** 测试进行中锁定当前配置页，防止切换到另一套测试配置界面。 */
export function useConfigTestPageLock(
  path: ConfigTestPath,
  testRunning: boolean,
  starting: boolean,
  scenarioRunId?: string,
) {
  const { acquireLock, releaseLock } = useConfigTestLock();

  useEffect(() => {
    if (testRunning || starting) {
      acquireLock(path, scenarioRunId);
      return;
    }
    releaseLock(path);
  }, [path, testRunning, starting, scenarioRunId, acquireLock, releaseLock]);
}
