/** 平台日志时间为 UTC 落库；展示时转为浏览器/电脑本地时区。 */

function normalizeUtcIso(iso: string): string {
  const trimmed = iso.trim();
  if (!trimmed) return trimmed;
  if (/[zZ]|[+-]\d{2}:\d{2}$/.test(trimmed)) {
    return trimmed;
  }
  return `${trimmed}Z`;
}

/** 将 API 返回的 UTC 时间格式化为本地 `YYYY-MM-DD HH:mm:ss`。 */
export function formatPlatformLocalTime(iso: string | null | undefined): string {
  if (!iso) return '-';
  const parsed = new Date(normalizeUtcIso(iso));
  if (Number.isNaN(parsed.getTime())) {
    return iso.replace('T', ' ').replace(/\.\d+/, '');
  }
  const parts = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).formatToParts(parsed);
  const get = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? '';
  return `${get('year')}-${get('month')}-${get('day')} ${get('hour')}:${get('minute')}:${get('second')}`;
}
