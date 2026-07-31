/** CMW500 WiFi 模块常量（仅供 TestConfigCmw500 使用） */

export type WifiStandardId = '802.11a' | '802.11b' | '802.11g';

export type WifiChannelSelection = Record<WifiStandardId, number[]>;

export type WifiStandardDef = {
  id: WifiStandardId;
  label: string;
  band: '2.4GHz' | '5GHz';
  /** CMW500 PER/DFDef 最高阶调制（NHT） */
  maxModulation: string;
  /** 该标准全部可勾选信道 */
  allChannels: number[];
  /** 3 信道快捷预设 */
  top3: number[];
};

/** 802.11a 5GHz 20MHz 全信道（UNII-1/2/3，含 DFS） */
export const WIFI_11A_ALL_CHANNELS: number[] = [
  36, 40, 44, 48,
  52, 56, 60, 64,
  100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
  149, 153, 157, 161, 165,
];

export const WIFI_24G_ALL_CHANNELS: number[] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13];

export const WIFI_STANDARDS: WifiStandardDef[] = [
  {
    id: '802.11a',
    label: '802.11a',
    band: '5GHz',
    maxModulation: 'Q6M34 · 64-QAM 3/4 · 54 Mbps',
    allChannels: WIFI_11A_ALL_CHANNELS,
    top3: [36, 40, 149],
  },
  {
    id: '802.11b',
    label: '802.11b',
    band: '2.4GHz',
    maxModulation: 'C11Mbits · CCK · 11 Mbps',
    allChannels: WIFI_24G_ALL_CHANNELS,
    top3: [1, 6, 11],
  },
  {
    id: '802.11g',
    label: '802.11g',
    band: '2.4GHz',
    maxModulation: 'Q6M34 · 64-QAM 3/4 · 54 Mbps',
    allChannels: WIFI_24G_ALL_CHANNELS,
    top3: [1, 6, 11],
  },
];

export const DEFAULT_WIFI_STANDARDS: WifiStandardId[] = ['802.11a', '802.11b', '802.11g'];

export function wifiStandardById(stdId: WifiStandardId): WifiStandardDef | undefined {
  return WIFI_STANDARDS.find((item) => item.id === stdId);
}

export function defaultChannelsForStandard(
  stdId: WifiStandardId,
  mode: 'scan' | 'top3',
): number[] {
  const std = WIFI_STANDARDS.find((item) => item.id === stdId);
  if (!std) return [];
  return mode === 'top3' ? [...std.top3] : [...std.allChannels];
}

export function defaultWifiChannelSelection(mode: 'scan' | 'top3'): WifiChannelSelection {
  return {
    '802.11a': defaultChannelsForStandard('802.11a', mode),
    '802.11b': defaultChannelsForStandard('802.11b', mode),
    '802.11g': defaultChannelsForStandard('802.11g', mode),
  };
}

export function countSelectedWifiChannels(selection: WifiChannelSelection): number {
  return WIFI_STANDARDS.reduce(
    (total, std) => total + (selection[std.id]?.length ?? 0),
    0,
  );
}

export function activeWifiStandards(selection: WifiChannelSelection): WifiStandardId[] {
  return WIFI_STANDARDS
    .filter((std) => (selection[std.id]?.length ?? 0) > 0)
    .map((std) => std.id);
}

export function wifiChannelsFromSelection(
  selection: WifiChannelSelection,
): Array<{ standard: WifiStandardId; channel: number; band: string }> {
  const out: Array<{ standard: WifiStandardId; channel: number; band: string }> = [];
  for (const std of WIFI_STANDARDS) {
    const channels = selection[std.id] ?? [];
    for (const channel of channels) {
      out.push({ standard: std.id, channel, band: std.band });
    }
  }
  return out;
}

export function estimateWifiChannelCount(selection: WifiChannelSelection): number {
  return countSelectedWifiChannels(selection);
}

/** @deprecated 保留兼容旧调用签名 */
export function wifiChannelsFor(
  standards: WifiStandardId[],
  mode: 'scan' | 'top3' | null,
): Array<{ standard: WifiStandardId; channel: number; band: string }> {
  if (!mode) return [];
  const selection = defaultWifiChannelSelection(mode);
  for (const std of WIFI_STANDARDS) {
    if (!standards.includes(std.id)) {
      selection[std.id] = [];
    }
  }
  return wifiChannelsFromSelection(selection);
}
