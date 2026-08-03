/** 下载灵敏度 Excel（含最终灵敏度 + 测试过程 Log）。 */
export async function downloadSensitivityExport(runId: string): Promise<boolean> {
  try {
    const response = await fetch(`/api/export/run/${runId}/sensitivity.xlsx`);
    if (!response.ok) {
      return false;
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `sensitivity_${runId.slice(0, 8)}.xlsx`;
    anchor.click();
    URL.revokeObjectURL(url);
    return true;
  } catch {
    return false;
  }
}
