/** 相对亮屏计算差值的场景（其余非灭屏场景默认相对灭屏）。 */
export const SCREEN_ON_DIFFERENCE_SCENARIOS = new Set([
  'cpu_stress',
  'front_camera',
  'rear_camera',
  'wide_preview',
  'tele_preview',
]);

export function differenceBaselineScenario(
  scenario: string,
): 'screen_off' | 'screen_on' | null {
  if (scenario === 'screen_off') return null;
  if (SCREEN_ON_DIFFERENCE_SCENARIOS.has(scenario)) return 'screen_on';
  return 'screen_off';
}

export function differenceColumnTitle(scenario: string): string {
  if (SCREEN_ON_DIFFERENCE_SCENARIOS.has(scenario)) {
    return `${scenario} 相对亮屏差值(dB)`;
  }
  return `${scenario} 相对灭屏差值(dB)`;
}
