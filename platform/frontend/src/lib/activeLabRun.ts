const ACTIVE_LAB_RUN_KEY = 'desense_active_lab_run_id';

export function saveActiveLabRunId(runId: string): void {
  localStorage.setItem(ACTIVE_LAB_RUN_KEY, runId);
}

export function readActiveLabRunId(): string | null {
  const value = localStorage.getItem(ACTIVE_LAB_RUN_KEY);
  return value && value.trim() ? value.trim() : null;
}

export function clearActiveLabRunId(): void {
  localStorage.removeItem(ACTIVE_LAB_RUN_KEY);
}

export interface ActiveLabRunResponse {
  active: boolean;
  test_run_id?: string | null;
  status?: string;
  progress_line?: string;
}
