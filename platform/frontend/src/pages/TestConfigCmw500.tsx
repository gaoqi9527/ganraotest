import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { Card, Collapse, Descriptions, Form, Select, Button, message, Space, Checkbox, Row, Col, Input, InputNumber, Tooltip, Table, Tag } from 'antd';
import { ApiOutlined, CaretRightOutlined, DisconnectOutlined, DownloadOutlined, PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined, SaveOutlined, StopOutlined } from '@ant-design/icons';
import api from '../api/client';
import { downloadSensitivityExport } from '../lib/downloadSensitivityExport';
import { formatPlatformLocalTime } from '../lib/formatPlatformTime';
import { differenceBaselineScenario, differenceColumnTitle } from '../lib/scenarioDifference';
import ExportPathPicker from '../components/ExportPathPicker';
import {
  clearActiveLabRunId,
  readActiveLabRunId,
  saveActiveLabRunId,
} from '../lib/activeLabRun';
import { useConfigTestPageLock } from '../hooks/useConfigTestPageLock';
import {
  WIFI_STANDARDS,
  countSelectedWifiChannels,
  defaultWifiChannelSelection,
  estimateWifiChannelCount,
  wifiChannelsFromSelection,
  type WifiChannelSelection,
  type WifiStandardId,
} from './cmw500/wifiStandards';

const APK_SCENARIOS = [
  { id: 'screen_off', label: '灭屏', screen: 'off', control: 'adb' },
  { id: 'screen_on', label: '亮屏', screen: 'on', control: 'adb' },
  { id: 'cpu_stress', label: 'CPU 满载', screen: 'on', control: 'apk' },
  { id: 'music', label: '音乐播放', screen: 'off', control: 'apk' },
  { id: 'front_camera', label: '前摄录像', screen: 'on', control: 'apk' },
  { id: 'rear_camera', label: '后摄录像', screen: 'on', control: 'apk' },
  { id: 'wide_preview', label: '广角预览', screen: 'on', control: 'apk' },
  { id: 'tele_preview', label: '长焦预览', screen: 'on', control: 'apk' },
  { id: 'flashlight', label: '闪光灯', screen: 'off', control: 'apk' },
  { id: 'glyph_torch', label: '灯带常亮', screen: 'off', control: 'apk' },
  { id: 'vibrator', label: '振动', screen: 'off', control: 'apk' },
] as const;
const DEFAULT_APK_SCENARIOS = APK_SCENARIOS.map((item) => item.id);

const LAB_TRANSPORT_HOST_KEY = 'lab.cmw500.instrument_host';
const LAB_TRANSPORT_PORT_KEY = 'lab.cmw500.instrument_port';
const CMW_DEFAULT_PORT = 5025;

function readRememberedTransport(): { host?: string; port?: number } {
  try {
    const host = String(localStorage.getItem(LAB_TRANSPORT_HOST_KEY) || '').trim();
    const portRaw = localStorage.getItem(LAB_TRANSPORT_PORT_KEY);
    const portNum = portRaw == null || portRaw === '' ? NaN : Number(portRaw);
    return {
      host: host || undefined,
      port: Number.isFinite(portNum) && portNum > 0 ? portNum : undefined,
    };
  } catch {
    return {};
  }
}

function rememberTransport(host?: string | null, port?: number | null) {
  try {
    const h = String(host || '').trim();
    if (h) {
      localStorage.setItem(LAB_TRANSPORT_HOST_KEY, h);
    }
    const portNum = Number(port);
    if (Number.isFinite(portNum) && portNum > 0) {
      localStorage.setItem(LAB_TRANSPORT_PORT_KEY, String(portNum));
    }
  } catch {
    // ignore quota / private mode
  }
}

function isCmwInstrument(item: any): boolean {
  // 仅按名称/id 识别，避免把误标 instrument_type=cmw500 的 MT8000 等算进来
  const name = String(item?.name || '').toLowerCase();
  const id = String(item?.id || '').toLowerCase();
  return name.includes('cmw500') || id.includes('cmw500');
}

function pickCmwInstrument(
  instruments: any[],
  tech: 'LTE' | 'WCDMA' | 'GSM' | 'WIFI',
): any | undefined {
  const list = instruments.filter(isCmwInstrument);
  if (tech === 'WIFI') {
    return list.find((item) => {
      const n = String(item.name || item.id || '').toLowerCase();
      return n.includes('wifi');
    }) || list[0];
  }
  const techKey = tech.toLowerCase();
  return (
    list.find((item) => {
      const n = String(item.name || item.id || '').toLowerCase();
      if (n.includes('wifi') || n.includes('sim')) return false;
      return n.includes(techKey);
    })
    || list.find((item) => {
      const n = String(item.name || item.id || '').toLowerCase();
      return !n.includes('wifi') && !n.includes('sim');
    })
    || list[0]
  );
}

type LiveLogRow = {
  key: string;
  systemTime: string;
  logType: 'search_log' | 'event_log';
  taskId?: number;
  scenario: string;
  band: string;
  dlChannel: string | number;
  ulChannel?: string | number;
  dlFreqMhz?: number;
  ulFreqMhz?: number;
  seq?: number;
  powerDbm?: number;
  bler?: number;
  stage?: string;
  txPowerDbm?: number;
  rsrpReport?: number;
  linkLost?: boolean;
  fineDebounced?: boolean;
  eventCategory?: string;
  eventLevel?: string;
  message?: string;
  details?: string;
};

type LiveSensitivityRow = {
  key: string;
  band: string;
  dlChannel: string | number;
  [field: string]: string | number | undefined;
};

type LabStep = {
  id: string;
  title: string;
  description: string;
};

type LabLogRow = {
  key: string;
  time: string;
  stepTitle: string;
  command: string;
  response: string;
  ok: boolean;
  optional?: boolean;
  registered?: boolean | null;
};

type BandIndexItem = {
  band: string;
  duplex: string;
  bandwidth_mhz: number;
  technology?: string;
  ul_start?: number;
  ul_end?: number;
  dl_start?: number;
  dl_end?: number;
  scan_step?: number;
  channel_count_top3?: number;
  channel_count_scan?: number;
  channels: Array<{ position: string; ul_channel: number; dl_channel: number }>;
};

type ChannelMode = 'scan' | 'custom';
type TechMode = 'WIFI';

const renderBandCheckboxLabel = (band: string, suffix?: string) => (
  <>
    <span style={{ fontWeight: 600, fontSize: 15 }}>{band}</span>
    {suffix ? <span style={{ fontSize: 12, color: '#666', marginLeft: 6 }}>{suffix}</span> : null}
  </>
);

const BANDS_PER_ROW = 7;

const BAND_FREQ_BASE: Record<string, { dlFreqMhz: number; ulFreqMhz: number; dlChannel: number; ulChannel: number; stepMhz: number }> = {
  B1: { dlFreqMhz: 2110.0, ulFreqMhz: 1920.0, dlChannel: 100, ulChannel: 18000, stepMhz: 0.1 },
  B2: { dlFreqMhz: 1930.0, ulFreqMhz: 1850.0, dlChannel: 900, ulChannel: 18700, stepMhz: 0.1 },
  B3: { dlFreqMhz: 1805.0, ulFreqMhz: 1710.0, dlChannel: 1575, ulChannel: 19575, stepMhz: 0.1 },
  B4: { dlFreqMhz: 2110.0, ulFreqMhz: 1710.0, dlChannel: 2175, ulChannel: 20175, stepMhz: 0.1 },
  B5: { dlFreqMhz: 869.0, ulFreqMhz: 824.0, dlChannel: 2525, ulChannel: 20525, stepMhz: 0.1 },
  B7: { dlFreqMhz: 2620.0, ulFreqMhz: 2500.0, dlChannel: 3100, ulChannel: 21100, stepMhz: 0.1 },
  B8: { dlFreqMhz: 925.0, ulFreqMhz: 880.0, dlChannel: 3625, ulChannel: 21625, stepMhz: 0.1 },
  B12: { dlFreqMhz: 729.0, ulFreqMhz: 699.0, dlChannel: 5095, ulChannel: 23095, stepMhz: 0.1 },
  B13: { dlFreqMhz: 746.0, ulFreqMhz: 777.0, dlChannel: 5180, ulChannel: 23180, stepMhz: 0.1 },
  B17: { dlFreqMhz: 734.0, ulFreqMhz: 704.0, dlChannel: 5730, ulChannel: 23730, stepMhz: 0.1 },
  B20: { dlFreqMhz: 791.0, ulFreqMhz: 832.0, dlChannel: 6150, ulChannel: 24150, stepMhz: 0.1 },
  B25: { dlFreqMhz: 1930.0, ulFreqMhz: 1850.0, dlChannel: 8040, ulChannel: 26040, stepMhz: 0.1 },
  B26: { dlFreqMhz: 859.0, ulFreqMhz: 814.0, dlChannel: 8690, ulChannel: 26690, stepMhz: 0.1 },
  B28: { dlFreqMhz: 758.0, ulFreqMhz: 703.0, dlChannel: 9210, ulChannel: 27210, stepMhz: 0.1 },
  B38: { dlFreqMhz: 2570.0, ulFreqMhz: 2570.0, dlChannel: 37750, ulChannel: 37750, stepMhz: 0.1 },
  B40: { dlFreqMhz: 2300.0, ulFreqMhz: 2300.0, dlChannel: 38650, ulChannel: 38650, stepMhz: 0.1 },
  B41: { dlFreqMhz: 2496.0, ulFreqMhz: 2496.0, dlChannel: 39650, ulChannel: 39650, stepMhz: 0.1 },
  N1: { dlFreqMhz: 2110.0, ulFreqMhz: 1920.0, dlChannel: 422000, ulChannel: 384000, stepMhz: 0.005 },
  N2: { dlFreqMhz: 1930.0, ulFreqMhz: 1850.0, dlChannel: 386000, ulChannel: 370000, stepMhz: 0.005 },
  N3: { dlFreqMhz: 1805.0, ulFreqMhz: 1710.0, dlChannel: 361000, ulChannel: 342000, stepMhz: 0.005 },
  N5: { dlFreqMhz: 869.0, ulFreqMhz: 824.0, dlChannel: 173800, ulChannel: 164800, stepMhz: 0.005 },
  N7: { dlFreqMhz: 2620.0, ulFreqMhz: 2500.0, dlChannel: 524000, ulChannel: 500000, stepMhz: 0.005 },
  N8: { dlFreqMhz: 925.0, ulFreqMhz: 880.0, dlChannel: 185000, ulChannel: 176000, stepMhz: 0.005 },
  N12: { dlFreqMhz: 729.0, ulFreqMhz: 699.0, dlChannel: 145800, ulChannel: 139800, stepMhz: 0.005 },
  N20: { dlFreqMhz: 791.0, ulFreqMhz: 832.0, dlChannel: 158200, ulChannel: 166400, stepMhz: 0.005 },
  N25: { dlFreqMhz: 1930.0, ulFreqMhz: 1850.0, dlChannel: 386000, ulChannel: 370000, stepMhz: 0.005 },
  N26: { dlFreqMhz: 859.0, ulFreqMhz: 814.0, dlChannel: 171800, ulChannel: 162800, stepMhz: 0.005 },
  N28: { dlFreqMhz: 758.0, ulFreqMhz: 703.0, dlChannel: 151600, ulChannel: 140600, stepMhz: 0.005 },
  N38: { dlFreqMhz: 2570.0, ulFreqMhz: 2570.0, dlChannel: 514000, ulChannel: 514000, stepMhz: 0.005 },
  N40: { dlFreqMhz: 2300.0, ulFreqMhz: 2300.0, dlChannel: 460000, ulChannel: 460000, stepMhz: 0.005 },
  N41: { dlFreqMhz: 2496.0, ulFreqMhz: 2496.0, dlChannel: 499200, ulChannel: 499200, stepMhz: 0.005 },
  N66: { dlFreqMhz: 2110.0, ulFreqMhz: 1710.0, dlChannel: 422000, ulChannel: 342000, stepMhz: 0.005 },
  N77: { dlFreqMhz: 3300.0, ulFreqMhz: 3300.0, dlChannel: 620000, ulChannel: 620000, stepMhz: 0.005 },
  N78: { dlFreqMhz: 3300.0, ulFreqMhz: 3300.0, dlChannel: 620000, ulChannel: 620000, stepMhz: 0.005 },
  N79: { dlFreqMhz: 4400.0, ulFreqMhz: 4400.0, dlChannel: 693334, ulChannel: 693334, stepMhz: 0.005 },
};

const channelToFreqMhz = (band: string, link: 'dl' | 'ul', channel: string | number | undefined): number | undefined => {
  const numeric = Number(channel);
  if (!Number.isFinite(numeric)) return undefined;
  const base = BAND_FREQ_BASE[String(band || '').toUpperCase()];
  if (!base) return undefined;
  const baseFreq = link === 'dl' ? base.dlFreqMhz : base.ulFreqMhz;
  const baseChannel = link === 'dl' ? base.dlChannel : base.ulChannel;
  return Number((baseFreq + (numeric - baseChannel) * base.stepMhz).toFixed(3));
};

const resolveBandFrequencies = (band: string, dlChannel: string | number | undefined, ulChannel: string | number | undefined) => ({
  dlFreqMhz: channelToFreqMhz(band, 'dl', dlChannel),
  ulFreqMhz: channelToFreqMhz(band, 'ul', ulChannel),
});

const bandCheckboxGroupStyle: CSSProperties = {
  display: 'grid',
  gridTemplateColumns: `repeat(${BANDS_PER_ROW}, minmax(0, 1fr))`,
  columnGap: 8,
  rowGap: 8,
  width: '100%',
  alignItems: 'center',
};

export default function TestConfigCmw500() {
  const [devices, setDevices] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [techMode] = useState<TechMode>('WIFI');
  const [selectedWifiChannels, setSelectedWifiChannels] = useState<WifiChannelSelection>(() => ({
    '802.11a': [],
    '802.11b': [],
    '802.11g': [],
  }));
  const [channelMode, setChannelMode] = useState<ChannelMode | null>('custom');
  const [starting, setStarting] = useState(false);
  const [pausingRun, setPausingRun] = useState(false);
  const [runPaused, setRunPaused] = useState(false);
  const [stoppingRun, setStoppingRun] = useState(false);
  const [scenarioDebugging, setScenarioDebugging] = useState(false);
  const [scenarioStopping, setScenarioStopping] = useState(false);
  const [apkInstalling, setApkInstalling] = useState(false);
  const [apkVerifying, setApkVerifying] = useState(false);
  const [tempWarningDisabling, setTempWarningDisabling] = useState(false);
  const [timeSyncing, setTimeSyncing] = useState(false);
  const [scenarioRunId, setScenarioRunId] = useState<string>();
  const [scenarioRunStatus, setScenarioRunStatus] = useState<string>();
  const [liveLogRows, setLiveLogRows] = useState<LiveLogRow[]>([]);
  const [liveSensitivityRows, setLiveSensitivityRows] = useState<LiveSensitivityRow[]>([]);
  const [liveSensitivityScenarios, setLiveSensitivityScenarios] = useState<string[]>([]);
  const [wifiLabSteps, setWifiLabSteps] = useState<LabStep[]>([]);
  const [wifiDebugStandard, setWifiDebugStandard] = useState<WifiStandardId>('802.11a');
  const [wifiDebugChannel, setWifiDebugChannel] = useState<number>(36);
  const [labConnected, setLabConnected] = useState(false);
  const [labHost, setLabHost] = useState('');
  const [labRunning, setLabRunning] = useState(false);
  const [labCurrentStep, setLabCurrentStep] = useState(0);
  const [labLogs, setLabLogs] = useState<LabLogRow[]>([]);
  const [labPreview, setLabPreview] = useState<any>(null);
  const [labPreviewLoading, setLabPreviewLoading] = useState(false);
  const scenarioPollTimer = useRef<number>();
  const autoExportedRunRef = useRef<string | null>(null);
  const reconnectAttemptedRef = useRef(false);
  const liveLogContainer = useRef<HTMLDivElement>(null);
  const [form] = Form.useForm();
  const testRunning = scenarioRunStatus === 'running';
  useConfigTestPageLock('/config-cmw500', testRunning, starting, scenarioRunId);

  useEffect(() => {
    Promise.all([
      api.get('/devices/'),
      api.get('/instruments/'),
      api.get('/lab/steps', { params: { technology: 'WIFI' } }),
    ]).then(([d, i, wifiStepRes]) => {
      setDevices(d.data);
      setWifiLabSteps(wifiStepRes.data || []);
      const cmwList = (i.data || []).filter(isCmwInstrument);
      setInstruments(cmwList);
      const first = pickCmwInstrument(cmwList, 'WIFI') || cmwList[0];
      if (first) {
        const remembered = readRememberedTransport();
        form.setFieldsValue({
          callbox_name: first.name,
          instrument_host: remembered.host || first.transport?.host || '',
          instrument_port: remembered.port
            ?? (Number(first.transport?.port) > 0 ? Number(first.transport.port) : CMW_DEFAULT_PORT),
        });
      }
    }).catch(() => message.error('加载配置失败'));
  }, []);

  useEffect(() => () => {
    if (scenarioPollTimer.current !== undefined) {
      window.clearInterval(scenarioPollTimer.current);
    }
  }, []);

  useEffect(() => {
    const container = liveLogContainer.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, [liveLogRows]);

  const selectedInstrumentId = () => (
    form.getFieldValue('callbox_name') || instruments[0]?.name || 'cmw500_lte'
  );

  const applyInstrumentTransportDefaults = (instrumentName: string) => {
    const inst = instruments.find(
      (item: any) => item.name === instrumentName || item.id === instrumentName,
    );
    if (!inst?.transport) return;
    const remembered = readRememberedTransport();
    // 优先用最近一次用户输入的 IP/端口，避免切制式/切 profile 弹回 yaml 旧地址
    form.setFieldsValue({
      instrument_host: remembered.host || inst.transport.host || '',
      instrument_port: remembered.port
        ?? (Number(inst.transport.port) > 0 ? Number(inst.transport.port) : CMW_DEFAULT_PORT),
    });
  };

  const connectLabInstrument = async () => {
    const connectStep = wifiLabSteps.find((step) => step.id === 'connect')
      || { id: 'connect', title: 'W0 连接', description: 'TCP 5025' };
    await runLabStepFor(connectStep, 0);
  };

  const wifiPacketCount = (values: Record<string, unknown>) => {
    const raw = values.wifi_packet_count;
    const n = typeof raw === 'number' ? raw : Number(raw);
    return Number.isFinite(n) && n >= 100 ? n : 100;
  };

  const wifiDebounceCount = (values: Record<string, unknown>) => {
    const raw = values.debounce_repeat_count;
    const n = typeof raw === 'number' ? raw : Number(raw);
    if (!Number.isFinite(n) || n <= 1) {
      return 1;
    }
    return Math.min(3, Math.round(n));
  };

  useEffect(() => {
    form.setFieldsValue({ debounce_repeat_count: 1 });
  }, [form]);

  const labPayload = () => {
    const values = form.getFieldsValue(true);
    return {
      technology: 'WIFI',
      band: wifiDebugStandard,
      wifi_standard: wifiDebugStandard,
      wifi_channel: wifiDebugChannel,
      dl_channel: wifiDebugChannel,
      ul_channel: wifiDebugChannel,
      instrument: {
        output_level_dbm: values.registration_power ?? -40,
        ext_loss: {
          ul_db: values.ul_loss_db ?? 25,
          dl_db: values.dl_loss_db ?? 25,
        },
        transport_host: String(values.instrument_host || '').trim() || undefined,
        transport_port: values.instrument_port ?? CMW_DEFAULT_PORT,
      },
      timeout_s: 5,
      wait_registration_s: 60,
      measurements_per_step: wifiPacketCount(values),
      target_bler: values.wifi_target_per ?? 0.1,
      debounce_repeat_count: wifiDebounceCount(values),
      sweep_start_dbm: values.power_start ?? -50,
      sweep_step_db: values.power_step ?? 1,
      sweep_stop_dbm: values.power_stop ?? -110,
      phone_serial: values.phone_serial || '',
      wifi_ap_ssid: 'CMW-AP',
      wifi_ap_security: 'open',
      wifi_ap_password: '',
    };
  };

  const loadLabPreview = async () => {
    message.info('WiFi 配置预览：标准/信道见分步调试区');
  };

  const refreshLabStatus = useCallback(async (instrumentId = selectedInstrumentId()) => {
    try {
      const response = await api.get(`/lab/${instrumentId}/status`);
      const connected = Boolean(response.data.connected);
      setLabConnected(connected);
      const host = response.data.host;
      const port = response.data.port;
      setLabHost(host ? `${host}:${port}` : '');
      // 仅在已连接时回写 IP，避免未连接时用 yaml 默认旧 IP 覆盖用户输入
      if (connected && host) {
        form.setFieldsValue({
          instrument_host: host,
          instrument_port: Number(port) > 0 ? Number(port) : CMW_DEFAULT_PORT,
        });
        rememberTransport(host, Number(port) > 0 ? Number(port) : CMW_DEFAULT_PORT);
      }
    } catch {
      setLabConnected(false);
      setLabHost('');
    }
  // The form instance and selected values are intentionally read only on user action.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instruments]);

  const disconnectLabInstrument = async () => {
    try {
      await api.post(`/lab/${selectedInstrumentId()}/disconnect`);
      setLabConnected(false);
      setLabHost('');
      message.success('已断开仪表');
    } catch {
      message.error('断开仪表失败');
    }
  };

  const selectedScenarios = (values: any) => APK_SCENARIOS
    .filter(({ id }) => values[`include_${id}`])
    .map(({ id, label, screen, control }) => ({
      name: id,
      display_name: `${id}（${label}）`,
      reference: id === 'screen_off',
      // music 不强制灭屏，也不做亮/灭屏校验，避免启动后再次 screen_off。
      phone_state: control === 'adb'
        ? { screen }
        : (id === 'music' ? { emc_module: id } : { emc_module: id, screen }),
    }));

  const runLabStepFor = async (step: LabStep, index: number) => {
    const wifiInst = pickCmwInstrument(instruments, 'WIFI');
    let instrumentId = wifiInst?.name || wifiInst?.id || selectedInstrumentId();
    if (wifiInst) {
      form.setFieldsValue({ callbox_name: instrumentId });
    } else {
      message.warning('未找到 CMW500 (WiFi) 仪表配置');
    }
    setLabRunning(true);
    setLabCurrentStep(index);
    try {
      if (step.id === 'preview') {
        message.info('预览配置请在“仪表状态”页面查看');
        return;
      }
      const payload = {
        ...labPayload(),
        technology: 'WIFI',
      };
      const response = await api.post(`/lab/${instrumentId}/steps/${step.id}`, payload);
      const results = response.data.results || [];
      if (results.length) {
        const time = new Date().toLocaleTimeString();
        setLabLogs((previous) => [
          ...results.map((result: any, resultIndex: number) => ({
            key: `${Date.now()}-${step.id}-${resultIndex}`,
            time,
            stepTitle: response.data.title || step.title,
            command: result.command || '',
            response: result.response || '',
            ok: result.optional ? true : result.ok !== false,
            optional: Boolean(result.optional),
            registered: result.registered,
          })),
          ...previous,
        ]);
      }
      if (
        (step.id === 'start_call' || step.id === 'answer_call')
        && Array.isArray(response.data.answer_actions)
        && response.data.answer_actions.length
      ) {
        const time = new Date().toLocaleTimeString();
        setLabLogs((previous) => [
          {
            key: `${Date.now()}-${step.id}-answer`,
            time,
            stepTitle: response.data.title || step.title,
            command: step.id === 'answer_call' ? 'ADB wait_ringing_and_answer' : 'ADB answer_incoming_call',
            response: [
              response.data.initial_phone_state
                ? `initial=${response.data.initial_phone_state}`
                : '',
              `phone=${response.data.phone_state ?? '?'}`,
              `CALLSTAT=${response.data.parsed_callstat ?? '?'}`,
              response.data.answer_actions.join(','),
            ].filter(Boolean).join(' | '),
            ok: response.data.ok !== false,
          },
          ...previous,
        ]);
      }
      if (
        (step.id === 'phone_connect_wifi' || step.id === 'wait_association')
        && response.data.phone_wifi
      ) {
        const time = new Date().toLocaleTimeString();
        const pw = response.data.phone_wifi as Record<string, unknown>;
        setLabLogs((previous) => [
          {
            key: `${Date.now()}-${step.id}-wifi`,
            time,
            stepTitle: response.data.title || step.title,
            command: 'ADB WiFi 状态',
            response: [
              `target=${response.data.wifi_ap_ssid ?? 'CMW-AP'}`,
              `ssid=${pw.ssid ?? '?'}`,
              `state=${pw.supplicant_state ?? '?'}`,
              `ip=${pw.ip_address ?? '-'}`,
              response.data.instrument_associated != null
                ? `instrument=${response.data.instrument_associated ? 'ASS' : '未关联'}`
                : '',
            ].filter(Boolean).join(' | '),
            ok: response.data.ok !== false,
          },
          ...previous,
        ]);
      }
      if (step.id === 'connect') {
        setLabConnected(Boolean(response.data.connected));
        const host = response.data.host;
        const port = response.data.port;
        setLabHost(host ? `${host}:${port}` : '');
        if (host) {
          form.setFieldsValue({
            instrument_host: host,
            instrument_port: Number(port) > 0 ? Number(port) : CMW_DEFAULT_PORT,
          });
          rememberTransport(host, Number(port) > 0 ? Number(port) : CMW_DEFAULT_PORT);
        }
        if (response.data.idn) {
          message.success(response.data.message || `已连接：${response.data.idn}`);
        }
      }
      if (response.data.ok === false) {
        message.error(
          response.data.hint
            || `${step.title} 有命令失败，请查看下方 SCPI 日志`,
        );
      } else if (step.id !== 'connect') {
        message.success(
          response.data.hint
            || response.data.message
            || response.data.summary
            || `${step.title} 完成`,
        );
      }
      // 连接成功后以本次 connect 结果为准；status 查询失败时不要把 UI 打回未连接
      try {
        const status = await api.get(`/lab/${instrumentId}/status`);
        if (step.id === 'connect' && response.data.connected) {
          setLabConnected(true);
          const host = status.data.host || response.data.host;
          const port = status.data.port || response.data.port;
          setLabHost(host ? `${host}:${port}` : '');
        } else {
          setLabConnected(Boolean(status.data.connected));
          const host = status.data.host;
          const port = status.data.port;
          setLabHost(host ? `${host}:${port}` : '');
        }
      } catch {
        if (step.id !== 'connect') {
          setLabConnected(false);
          setLabHost('');
        }
      }
    } catch (error: any) {
      if (step.id === 'connect') {
        setLabConnected(false);
        setLabHost('');
      }
      message.error(error?.response?.data?.detail || error.message || '仪表步骤执行失败');
    } finally {
      setLabRunning(false);
    }
  };

  const handleChannelModeToggle = (mode: ChannelMode, checked: boolean) => {
    if (checked) {
      setChannelMode(mode);
      if (mode === 'scan') {
        setSelectedWifiChannels(defaultWifiChannelSelection('scan'));
      }
      return;
    }
    setChannelMode((current) => (current === mode ? null : current));
  };

  const setWifiStandardChannels = (stdId: WifiStandardId, channels: number[]) => {
    setSelectedWifiChannels((prev) => ({
      ...prev,
      [stdId]: channels,
    }));
  };

  const handleStart = async () => {
    setStarting(true);
    try {
      const values = await form.validateFields();
      const channelCount = countSelectedWifiChannels(selectedWifiChannels);
      if (channelCount < 1) {
        message.error('请至少勾选一个 WiFi 信道（802.11a / b / g）');
        return;
      }
      if (channelMode !== 'scan' && channelMode !== 'custom') {
        message.error('请选择「扫频」或「自由选择信道」');
        return;
      }
      if (!values.phone_serial || !values.callbox_name) {
        message.error('请选择仪表和被测手机');
        return;
      }
      const scenarios = selectedScenarios(values);
      if (!scenarios.some((scenario) => scenario.name === 'screen_off')) {
        message.error('请保留 screen_off（灭屏）作为灵敏度基准态');
        return;
      }
      const wifiInst = pickCmwInstrument(instruments, 'WIFI');
      const callboxName = wifiInst?.name || wifiInst?.id || values.callbox_name;
      if (wifiInst) {
        form.setFieldsValue({ callbox_name: callboxName });
      }
      const wifiChannels = wifiChannelsFromSelection(selectedWifiChannels).map((item) => ({
        standard: item.standard,
        channel: item.channel,
      }));
      const res = await api.post(`/lab/${callboxName}/matrix-channel-batch`, {
        technology: 'WIFI',
        bands: [],
        wifi_channels: wifiChannels,
        channel_mode: channelMode,
        phone_serial: values.phone_serial,
        instrument: {
          output_level_dbm: values.registration_power,
          transport_host: String(values.instrument_host || '').trim() || undefined,
          transport_port: values.instrument_port ?? CMW_DEFAULT_PORT,
          ext_loss: {
            ul_db: values.ul_loss_db,
            dl_db: values.dl_loss_db,
          },
        },
        target_bler: values.wifi_target_per ?? 0.1,
        sweep_start_dbm: values.power_start,
        sweep_stop_dbm: values.power_stop,
        sweep_step_db: values.power_step,
        inter_scenario_start_offset_db: values.inter_scenario_start_offset_db ?? 10,
        inter_scenario_start_bump_max: values.inter_scenario_start_bump_max ?? 3,
        cooldown_enabled: Boolean(values.cooldown_enabled),
        cooldown_every_channels: values.cooldown_every_channels ?? 10,
        cooldown_rest_minutes: values.cooldown_rest_minutes ?? 5,
        measurements_per_step: wifiPacketCount(values),
        debounce_repeat_count: wifiDebounceCount(values),
        wait_registration_s: 60,
        iterations: values.iterations,
        stabilisation_delay_s: values.stab_delay,
        recovery_profile: values.recovery_profile,
        scenarios,
      });
      setScenarioRunId(res.data.test_run_id);
      saveActiveLabRunId(res.data.test_run_id);
      setScenarioRunStatus('running');
      setRunPaused(false);
      setLiveLogRows([]);
      setLiveSensitivityRows([]);
      setLiveSensitivityScenarios([]);
      message.success(
        `WiFi 矩阵批次已启动：${res.data.test_run_id.slice(0, 8)}（${res.data.task_count} 个任务）${
          values.cooldown_enabled
            ? ` · 降温：每 ${values.cooldown_every_channels ?? 10} 信道休息 ${values.cooldown_rest_minutes ?? 5} 分钟`
            : ''
        }`,
      );
      pollScenarioRun(res.data.test_run_id);
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : (detail?.[0]?.msg || '启动测试失败'));
    } finally {
      setStarting(false);
    }
  };

  const buildLiveLogRows = (
    tasks: any[],
    taskById: Map<number, any>,
    pointResponses: { task: any; points: any[] }[],
    events: any[],
  ): LiveLogRow[] => {
    const rows: LiveLogRow[] = [];
    pointResponses.forEach(({ task, points }) => {
      points.forEach((point: any) => {
        const freqs = resolveBandFrequencies(task.band, task.dl_channel, task.ul_channel);
        const detail = [
          point.callstatic === null || point.callstatic === undefined ? '' : `CALLSTATIC=${point.callstatic}`,
          point.callstat === null || point.callstat === undefined ? '' : `CALLSTAT=${point.callstat}`,
          point.link_lost ? '链路中断' : '',
          point.link_abort_reason || '',
        ].filter(Boolean).join('；');
        rows.push({
          key: `point-${task.id}-${point.seq}`,
          systemTime: point.measured_at || '',
          logType: 'search_log',
          taskId: task.id,
          scenario: task.scenario,
          band: task.band,
          dlChannel: task.dl_channel,
          ulChannel: task.ul_channel,
          dlFreqMhz: freqs.dlFreqMhz,
          ulFreqMhz: freqs.ulFreqMhz,
          seq: point.seq,
          powerDbm: point.power_dbm,
          bler: point.bler,
          stage: point.stage || '',
          txPowerDbm: point.tx_power_dbm,
          rsrpReport: point.rsrp_report,
          linkLost: point.link_lost,
          fineDebounced: point.fine_debounced,
          details: detail,
        });
      });
    });
    events.forEach((event: any) => {
      const task = taskById.get(event.task_record_id);
      const payload = event.payload || {};
      const band = task?.band || payload.band || '';
      const dlChannel = task?.dl_channel ?? payload.dl_channel ?? '';
      const ulChannel = task?.ul_channel ?? payload.ul_channel ?? '';
      const freqs = resolveBandFrequencies(band, dlChannel, ulChannel);
      rows.push({
        key: `event-${event.id}`,
        systemTime: event.created_at || '',
        logType: 'event_log',
        taskId: event.task_record_id || undefined,
        scenario: task?.scenario || '',
        band,
        dlChannel,
        ulChannel,
        dlFreqMhz: freqs.dlFreqMhz,
        ulFreqMhz: freqs.ulFreqMhz,
        eventCategory: event.category || '',
        eventLevel: event.level || '',
        message: event.message || '',
        details: event.payload ? JSON.stringify(event.payload) : '',
      });
    });
    rows.sort((a, b) => a.systemTime.localeCompare(b.systemTime) || a.key.localeCompare(b.key));
    return rows;
  };

  const refreshLiveLogsForRun = async (runId: string) => {
    const [statusRes, eventsRes] = await Promise.all([
      api.get(`/lab/runs/${runId}/status`),
      api.get(`/lab/runs/${runId}/events`),
    ]);
    const tasks = statusRes.data.tasks || [];
    const taskById = new Map<number, any>(tasks.map((task: any) => [task.id, task]));
    const pointResponses = await Promise.all(tasks.map(async (task: any) => {
      const response = await api.get(`/lab/tasks/${task.id}/search-log`);
      return { task, points: response.data.points || [] };
    }));
    return buildLiveLogRows(tasks, taskById, pointResponses, eventsRes.data.events || []);
  };

  const pollScenarioRun = (runId: string) => {
    if (scenarioPollTimer.current !== undefined) {
      window.clearInterval(scenarioPollTimer.current);
    }

    const refresh = async () => {
      try {
        const [statusRes, eventsRes, resultsRes, controlRes] = await Promise.all([
          api.get(`/lab/runs/${runId}/status`),
          api.get(`/lab/runs/${runId}/events`),
          api.get(`/results/run/${runId}`),
          api.get(`/lab/runs/${runId}/control`),
        ]);
        const status = String(statusRes.data.status || '');
        const paused = Boolean(controlRes.data.paused);
        setRunPaused(paused);
        const tasks = statusRes.data.tasks || [];
        const taskById = new Map<number, any>(tasks.map((task: any) => [task.id, task]));
        const resultById = new Map<number, any>(
          (resultsRes.data || []).map((result: any) => [result.id, result]),
        );
        const pointResponses = await Promise.all(tasks.map(async (task: any) => {
          const response = await api.get(`/lab/tasks/${task.id}/search-log`);
          return { task, points: response.data.points || [] };
        }));

        const rows = buildLiveLogRows(
          tasks,
          taskById,
          pointResponses,
          eventsRes.data.events || [],
        );
        if (!paused) {
          setLiveLogRows(rows);
        }

        const scenarios = Array.from(
          new Set<string>(tasks.map((task: any) => String(task.scenario))),
        );
        const summaryByChannel = new Map<string, LiveSensitivityRow>();
        pointResponses.forEach(({ task, points }) => {
          const key = `${task.band}-${task.dl_channel}`;
          const summary: LiveSensitivityRow = summaryByChannel.get(key) || {
            key,
            band: task.band,
            dlChannel: task.dl_channel,
          };
          const finalResult = task.result_id ? resultById.get(task.result_id) : undefined;
          // 仅展示算法收敛后的正式结果；断链/重测过程中的下探点不得当作最终灵敏度。
          if (task.status === 'pass' && finalResult?.sensitivity_dbm != null) {
            summary[task.scenario] = finalResult.sensitivity_dbm;
          } else if (task.status === 'running') {
            const lastAlgoPoint = [...points].reverse().find(
              (point: any) => point.sensitivity_dbm != null,
            );
            if (lastAlgoPoint?.sensitivity_dbm != null) {
              summary[task.scenario] = lastAlgoPoint.sensitivity_dbm;
            }
          }
          summaryByChannel.set(key, summary);
        });
        const summaryRows = Array.from(summaryByChannel.values());
        summaryRows.forEach((summary) => {
          scenarios.forEach((scenario) => {
            const baseline = differenceBaselineScenario(scenario);
            if (!baseline) return;
            const power = summary[scenario];
            const baselinePower = summary[baseline];
            if (typeof power === 'number' && typeof baselinePower === 'number') {
              summary[`${scenario}_difference`] = Number((power - baselinePower).toFixed(2));
            }
          });
        });
        setLiveSensitivityScenarios(scenarios);
        setLiveSensitivityRows(summaryRows);
        setScenarioRunStatus(status);
        if (status !== 'running') {
          clearActiveLabRunId();
          setRunPaused(false);
          if (scenarioPollTimer.current !== undefined) {
            window.clearInterval(scenarioPollTimer.current);
            scenarioPollTimer.current = undefined;
          }
          if (autoExportedRunRef.current !== runId) {
            autoExportedRunRef.current = runId;
            const exportPath = String(statusRes.data.export_path || '').trim();
            void downloadSensitivityExport(runId).then((ok) => {
              if (status === 'completed') {
                if (ok) {
                  message.success(
                    exportPath
                      ? `矩阵批次已完成，Excel 已自动下载并保存至 ${exportPath}`
                      : '矩阵批次已完成，Excel 已自动下载',
                  );
                } else {
                  message.success('矩阵批次已完成');
                }
              } else if (ok) {
                message.warning(`批次结束（${status}），Excel 已自动下载`);
              } else {
                message.warning(`批次结束，状态：${status}`);
              }
            });
          }
        }
      } catch {
        if (scenarioPollTimer.current !== undefined) {
          window.clearInterval(scenarioPollTimer.current);
          scenarioPollTimer.current = undefined;
        }
        setScenarioRunStatus('unknown');
      }
    };

    void refresh();
    scenarioPollTimer.current = window.setInterval(() => { void refresh(); }, 1500);
  };

  const reconnectActiveRun = useCallback(async () => {
    if (reconnectAttemptedRef.current) {
      return;
    }
    reconnectAttemptedRef.current = true;
    try {
      const activeRes = await api.get('/lab/runs/active');
      const active = activeRes.data;
      if (active?.active && active.test_run_id) {
        const runId = String(active.test_run_id);
        saveActiveLabRunId(runId);
        setScenarioRunId(runId);
        setScenarioRunStatus(String(active.status || 'running'));
        setRunPaused(Boolean(active.paused));
        message.info(`已恢复连接进行中的批次 ${runId.slice(0, 8)}…`);
        pollScenarioRun(runId);
        return;
      }

      const storedRunId = readActiveLabRunId();
      if (!storedRunId) {
        return;
      }
      const [statusRes, controlRes] = await Promise.all([
        api.get(`/lab/runs/${storedRunId}/status`),
        api.get(`/lab/runs/${storedRunId}/control`),
      ]);
      const status = String(statusRes.data.status || '');
      // 强制退出后 SQLite 可遗留 status=running；仅真实后台 task 存在时恢复锁定状态。
      if (!controlRes.data.active) {
        clearActiveLabRunId();
        return;
      }
      setScenarioRunId(storedRunId);
      setScenarioRunStatus(status || 'running');
      setRunPaused(Boolean(controlRes.data.paused));
      message.info(`已恢复连接进行中的批次 ${storedRunId.slice(0, 8)}…`);
      pollScenarioRun(storedRunId);
    } catch {
      // 后端尚未就绪或没有活动批次时无需提示。
    }
  }, []);

  useEffect(() => {
    void reconnectActiveRun();
  }, [reconnectActiveRun]);

  const exportScenarioRun = () => {
    if (!scenarioRunId) {
      message.warning('请先启动矩阵批次');
      return;
    }
    void downloadSensitivityExport(scenarioRunId).then((ok) => {
      if (!ok) {
        message.error('导出失败，请稍后重试');
      }
    });
  };

  const handlePauseOrContinueTest = async () => {
    if (!scenarioRunId) {
      message.warning('当前没有运行中的测试批次');
      return;
    }
    setPausingRun(true);
    try {
      if (runPaused) {
        await api.post(`/lab/runs/${scenarioRunId}/continue`);
        setRunPaused(false);
        const rows = await refreshLiveLogsForRun(scenarioRunId);
        setLiveLogRows(rows);
        message.success('已继续测试：从暂停处恢复平台控制');
      } else {
        await api.post(`/lab/runs/${scenarioRunId}/pause`);
        setRunPaused(true);
        message.info('已暂停测试：当前控制动作完成后停止，日志监控已冻结');
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || (runPaused ? '继续测试失败' : '暂停测试失败'));
    } finally {
      setPausingRun(false);
    }
  };

  const handleStopTest = async () => {
    if (!scenarioRunId) {
      message.warning('当前没有运行中的测试批次');
      return;
    }
    const values = form.getFieldsValue(true);
    setStoppingRun(true);
    try {
      await api.post(`/lab/runs/${scenarioRunId}/stop`, {
        output_level_dbm: values.registration_power ?? -55,
      });
      await new Promise((resolve) => { window.setTimeout(resolve, 600); });
      const rows = await refreshLiveLogsForRun(scenarioRunId);
      setLiveLogRows(rows);
      message.success(`已停止测试：当前 log 已保存（${rows.length} 条）`);
      clearActiveLabRunId();
      setRunPaused(false);
      setScenarioRunStatus('cancelled');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '停止测试失败');
    } finally {
      setStoppingRun(false);
    }
  };

  const handleScenarioDebug = async () => {
    const values = form.getFieldsValue(true);
    const selectedScenarios = APK_SCENARIOS.filter(
      ({ id }) => values[`include_${id}`],
    );

    if (selectedScenarios.length === 0) {
      message.warning('请选择一个场景后再调试');
      return;
    }
    if (selectedScenarios.length > 1) {
      message.warning('场景调试一次仅支持勾选一个场景，请取消其他勾选项');
      return;
    }
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    const scenario = selectedScenarios[0];
    setScenarioDebugging(true);
    try {
      await api.post('/devices/scenario-debug', {
        phone_serial: values.phone_serial,
        module_id: scenario.id,
        screen: scenario.screen,
      });
      message.success(`已在手机 APK 启动 ${scenario.id}（${scenario.label}）`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '场景调试启动失败');
    } finally {
      setScenarioDebugging(false);
    }
  };

  const handleScenarioStop = async () => {
    const values = form.getFieldsValue(true);
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    setScenarioStopping(true);
    try {
      await api.post('/devices/scenario-debug/stop', {
        phone_serial: values.phone_serial,
      });
      message.success('已停止手机 APK 当前场景');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '场景停止失败');
    } finally {
      setScenarioStopping(false);
    }
  };

  const setAllScenarios = (checked: boolean) => {
    form.setFieldsValue(
      Object.fromEntries(APK_SCENARIOS.map(({ id }) => [`include_${id}`, checked])),
    );
  };

  const handleDisableTemperatureWarning = async () => {
    const values = form.getFieldsValue(true);
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    setTempWarningDisabling(true);
    try {
      await api.post('/devices/disable-temperature-warning', {
        phone_serial: values.phone_serial,
      });
      message.success('已关闭高温告警弹窗（show_temperature_warning=0）');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '关闭高温告警失败');
    } finally {
      setTempWarningDisabling(false);
    }
  };

  const handleSyncPhoneTime = async () => {
    const values = form.getFieldsValue(true);
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    setTimeSyncing(true);
    try {
      const response = await api.post('/devices/sync-time', {
        phone_serial: values.phone_serial,
      });
      const { pc_time: pcTime, phone_time_after: phoneTimeAfter, timezone } = response.data;
      message.success(
        `手机时间已同步为电脑时间：${pcTime}${timezone ? `（${timezone}）` : ''}${phoneTimeAfter ? `，手机当前：${phoneTimeAfter}` : ''}`,
      );
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '同步手机时间失败');
    } finally {
      setTimeSyncing(false);
    }
  };

  const handleApkInstall = async () => {
    const values = form.getFieldsValue(true);
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    setApkInstalling(true);
    try {
      await api.post('/devices/emc-apk/install', { phone_serial: values.phone_serial });
      message.success('EMC_Test.apk 安装成功，请再执行 APK 校验');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || 'APK 安装失败');
    } finally {
      setApkInstalling(false);
    }
  };

  const handleApkVerify = async () => {
    const values = form.getFieldsValue(true);
    if (!values.phone_serial) {
      message.error('请选择被测手机');
      return;
    }

    setApkVerifying(true);
    try {
      await api.post('/devices/emc-apk/verify', { phone_serial: values.phone_serial });
      message.success('APK 校验完成：Glyph 灯带权限已授权');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || 'APK 校验失败');
    } finally {
      setApkVerifying(false);
    }
  };

  return (
    <div className="test-config-page cmw500-config-page" style={{ maxWidth: 1680, margin: '0 auto' }}>
      <h2 style={{ margin: '0 0 12px' }}>测试配置 CMW500</h2>
      <Form form={form} layout="vertical" size="small" disabled={testRunning} initialValues={{
        callbox_name: instruments[0]?.name,
        phone_serial: devices[0]?.serial,
        target_bler: 0.05, stab_delay: 3, iterations: 1,
        recovery_profile: 'default',
        power_start: -50, power_stop: -110, power_step: 1,
        inter_scenario_start_offset_db: 10,
        inter_scenario_start_bump_max: 3,
        cooldown_enabled: false,
        cooldown_every_channels: 10,
        cooldown_rest_minutes: 5,
        subframes: 200, debounce_repeat_count: 1,
        wcdma_target_ber: 0.001,
        wcdma_ber_sample: 10000,
        wcdma_test_loop: 'MODE1',
        gsm_target_ber: 0.024,
        gsm_ber_sample: 10000,
        wifi_target_per: 0.1,
        wifi_packet_count: 100,
        registration_power: -40, ul_loss_db: 25, dl_loss_db: 25,
        instrument_host: '', instrument_port: CMW_DEFAULT_PORT,
        ...Object.fromEntries(DEFAULT_APK_SCENARIOS.map((id) => [`include_${id}`, true])),
      }}>
        <Card
          title={<span>CMW500 WiFi 仪表连接</span>}
          size="small"
          style={{ marginBottom: 8 }}
          bodyStyle={{ display: 'none' }}
          extra={
            <Space wrap align="center" size="small">
              <Tooltip title="Raw Socket 目标 IP；会记住最近一次输入">
                <Form.Item name="instrument_host" noStyle>
                  <Input
                    placeholder="仪表 IP"
                    style={{ width: 132 }}
                    disabled={labConnected}
                    onBlur={(e) => {
                      rememberTransport(e.target.value, form.getFieldValue('instrument_port'));
                    }}
                    onPressEnter={(e) => {
                      rememberTransport(
                        (e.target as HTMLInputElement).value,
                        form.getFieldValue('instrument_port'),
                      );
                    }}
                  />
                </Form.Item>
              </Tooltip>
              <Tooltip title="CMW500 默认远程端口 5025（以台面为准）">
                <Form.Item name="instrument_port" noStyle>
                  <InputNumber
                    style={{ width: 96 }}
                    disabled={labConnected}
                    min={1}
                    max={65535}
                    placeholder="5025"
                    onChange={(port) => {
                      rememberTransport(form.getFieldValue('instrument_host'), Number(port));
                    }}
                  />
                </Form.Item>
              </Tooltip>
              <Tag color={labConnected ? 'green' : 'default'}>
                {labConnected ? `已连接 ${labHost}` : '未连接'}
              </Tag>
              <Button size="small" icon={<ReloadOutlined />} onClick={() => refreshLabStatus()} disabled={testRunning}>
                刷新
              </Button>
              {labConnected ? (
                <>
                  <Button size="small" icon={<DisconnectOutlined />} onClick={disconnectLabInstrument} disabled={testRunning}>
                    断开
                  </Button>
                  <Button
                    size="small"
                    icon={<ApiOutlined />}
                    onClick={() => { void connectLabInstrument(); }}
                    loading={labRunning}
                    disabled={testRunning}
                  >
                    重连 WiFi
                  </Button>
                </>
              ) : (
                <Button
                  size="small"
                  type="primary"
                  icon={<ApiOutlined />}
                  onClick={() => { void connectLabInstrument(); }}
                  loading={labRunning}
                  disabled={testRunning}
                >
                  连接仪表 (WiFi)
                </Button>
              )}
            </Space>
          }
        />

        <Row gutter={[8, 8]} align="stretch">
          <Col xs={24} lg={12} style={{ display: 'flex', flexDirection: 'column' }}>
            <Row gutter={[8, 8]} align="stretch">
              <Col xs={24} md={16}>
            <Card title="设备与仪表" size="small" style={{ height: '100%' }}>
              <Row gutter={8}>
                <Col xs={24} md={12}>
                  <Form.Item name="callbox_name" label="仪表" rules={[{ required: true, message: '请选择仪表' }]}>
                    <Select
                      onChange={(instrumentId) => {
                        applyInstrumentTransportDefaults(instrumentId);
                        void refreshLabStatus(instrumentId);
                      }}
                      options={instruments
                        .filter(isCmwInstrument)
                        .map((i: any) => ({ value: i.name, label: i.name }))}
                      placeholder="选择仪表"
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} md={12}>
                  <Form.Item name="phone_serial" label="手机" rules={[{ required: true, message: '请选择手机' }]}>
                    <Select
                      options={devices.map((d: any) => ({ value: d.serial, label: `${d.serial} (${d.model || '未知'})` }))}
                      placeholder="ADB 设备"
                      notFoundContent="未检测到 ADB 设备"
                    />
                  </Form.Item>
                </Col>
                <Col xs={8}>
                  <Form.Item name="registration_power" label="OLVL (dBm)">
                    <InputNumber min={-100} max={0} step={1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8}>
                  <Form.Item name="ul_loss_db" label="UL 线损">
                    <InputNumber min={0} max={100} step={0.1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8}>
                  <Form.Item name="dl_loss_db" label="DL 线损">
                    <InputNumber min={0} max={100} step={0.1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
              </Row>
              <Collapse
                size="small"
                ghost
                items={[{
                  key: 'preview',
                  label: '配置预览',
                  extra: (
                    <Button
                      size="small"
                      type="link"
                      onClick={(e) => { e.stopPropagation(); void loadLabPreview(); }}
                      loading={labPreviewLoading}
                    >
                      刷新
                    </Button>
                  ),
                  children: labPreview?.setup ? (
                    <Descriptions size="small" column={3}>
                      <Descriptions.Item label="SIM">{labPreview.setup.sim_model || '-'}</Descriptions.Item>
                      <Descriptions.Item label="DLCHAN">{labPreview.setup.dl_channel ?? '-'}</Descriptions.Item>
                      <Descriptions.Item label="ULCHAN">{labPreview.setup.ul_channel ?? '-'}</Descriptions.Item>
                      <Descriptions.Item label="带宽">{labPreview.setup.bandwidth_mhz ?? '-'} MHz</Descriptions.Item>
                      <Descriptions.Item label="OLVL">{labPreview.setup.output_level_dbm ?? '-'} dBm</Descriptions.Item>
                      <Descriptions.Item label="线损 UL/DL">
                        {labPreview.setup.ext_loss_ul_db ?? '-'} / {labPreview.setup.ext_loss_dl_db ?? '-'} dB
                      </Descriptions.Item>
                    </Descriptions>
                  ) : (
                    <span>-</span>
                  ),
                }]}
              />
            </Card>
              </Col>

              <Col xs={24} md={8}>
            <Card title="APK" size="small" style={{ height: '100%' }}>
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Button block size="small" onClick={handleApkInstall} loading={apkInstalling} disabled={testRunning}>
                  安装 EMC_Test.apk
                </Button>
                <Button block size="small" onClick={handleApkVerify} loading={apkVerifying} disabled={testRunning}>
                  APK 校验（Glyph）
                </Button>
                <Button
                  block
                  size="small"
                  onClick={handleDisableTemperatureWarning}
                  loading={tempWarningDisabling}
                  disabled={testRunning}
                >
                  关闭高温告警弹窗
                </Button>
                <Button
                  block
                  size="small"
                  onClick={handleSyncPhoneTime}
                  loading={timeSyncing}
                  disabled={testRunning}
                >
                  同步手机时间到电脑
                </Button>
              </Space>
            </Card>
              </Col>
            </Row>

            <Card
              title="测试场景"
              size="small"
              style={{ marginTop: 8, flex: 1 }}
              extra={(
                <Space size={4}>
                  <Button size="small" disabled={testRunning} onClick={() => setAllScenarios(true)}>全选</Button>
                  <Button size="small" disabled={testRunning} onClick={() => setAllScenarios(false)}>全部取消</Button>
                  <Button size="small" icon={<PlayCircleOutlined />} onClick={handleScenarioDebug} loading={scenarioDebugging} disabled={testRunning}>调试</Button>
                  <Button size="small" danger onClick={handleScenarioStop} loading={scenarioStopping} disabled={testRunning}>停止</Button>
                </Space>
              )}
            >
              <Row gutter={[4, 0]}>
                {APK_SCENARIOS.map(({ id, label }) => (
                  <Col xs={12} sm={8} md={6} key={id}>
                    <Form.Item name={`include_${id}`} valuePropName="checked" style={{ marginBottom: 2 }}>
                      <Checkbox style={{ fontSize: 12 }}>{label}</Checkbox>
                    </Form.Item>
                  </Col>
                ))}
              </Row>
            </Card>
          </Col>

          <Col xs={24} lg={12}>
            <Card title="WiFi 灵敏度与扫功率参数" size="small" style={{ height: '100%' }}>
              <Row gutter={8}>
                <Col xs={8} sm={6}>
                  <Form.Item name="wifi_target_per" label="目标 PER">
                    <InputNumber min={0.01} max={0.50} step={0.01} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="wifi_packet_count" label="发包数" initialValue={100}>
                    <InputNumber min={100} max={100000} step={100} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="stab_delay" label="稳定 (s)">
                    <InputNumber min={0.5} max={10} step={0.5} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_start" label="起始 (dBm)">
                    <InputNumber min={-100} max={0} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_step" label="步进 (dB)">
                    <InputNumber min={0.5} max={5} step={0.5} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_stop" label="终止 (dBm)">
                    <InputNumber min={-130} max={0} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item
                    name="inter_scenario_start_offset_db"
                    label="同信道场景回退 (dB)"
                    tooltip="同一信道测试下一场景时，起始下探功率 = min(仪表输出电平, 上一场景灵敏度 + 本值)；首场景仍用「起始」"
                  >
                    <InputNumber min={0} max={30} step={1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item
                    name="inter_scenario_start_bump_max"
                    label="失败加码次数"
                    tooltip="同信道切换场景后，重连重试首点仍失败时，起扫功率每次再加「同信道场景回退」值，最多加码 N 次"
                  >
                    <InputNumber min={0} max={10} step={1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item
                    name="debounce_repeat_count"
                    label="防抖"
                    tooltip="WiFi 默认 1：粗扫每点测 1 次；首次超 PER 门限同功率复测 1 次，仍 FAIL 再二分"
                    initialValue={1}
                  >
                    <InputNumber min={1} max={3} step={1} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={16} sm={12}>
                  <Form.Item name="recovery_profile" label="恢复策略">
                    <Select
                      options={[
                        { value: 'default', label: 'default（平衡）' },
                        { value: 'conservative', label: 'conservative（保守）' },
                        { value: 'aggressive', label: 'aggressive（激进）' },
                      ]}
                    />
                  </Form.Item>
                </Col>
              </Row>
              <Row gutter={8} style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid #f0f0f0' }}>
                <Col span={24}>
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>手机降温休息（可选，默认关闭）</div>
                  <div style={{ color: '#666', fontSize: 12, marginBottom: 8 }}>
                    不勾选则全程连续测试；勾选后，每完成 N 个 WiFi 信道的全部场景，进入下一信道前灭屏休息。
                  </div>
                </Col>
                <Col span={24}>
                  <Form.Item
                    name="cooldown_enabled"
                    valuePropName="checked"
                    style={{ marginBottom: 8 }}
                  >
                    <Checkbox>启用信道间降温休息</Checkbox>
                  </Form.Item>
                </Col>
                <Form.Item noStyle shouldUpdate={(prev, cur) => (
                  prev.cooldown_enabled !== cur.cooldown_enabled
                  || prev.cooldown_every_channels !== cur.cooldown_every_channels
                  || prev.cooldown_rest_minutes !== cur.cooldown_rest_minutes
                )}>
                  {({ getFieldValue }) => (
                    getFieldValue('cooldown_enabled') ? (
                      <>
                        <Col xs={24} sm={12}>
                          <Form.Item
                            name="cooldown_every_channels"
                            label="休息间隔"
                            tooltip="完成该数量的 WiFi 信道（含全部场景）后，在开始下一信道前休息"
                          >
                            <InputNumber min={1} max={200} step={1} addonAfter="个信道" style={{ width: '100%' }} />
                          </Form.Item>
                          <Space size={6} wrap style={{ marginTop: -8, marginBottom: 12 }}>
                            <span style={{ color: '#888', fontSize: 12 }}>快捷：</span>
                            {[8, 10, 12, 15, 20].map((n) => (
                              <Button
                                key={n}
                                size="small"
                                type={getFieldValue('cooldown_every_channels') === n ? 'primary' : 'default'}
                                onClick={() => form.setFieldsValue({ cooldown_every_channels: n })}
                              >
                                每 {n} 个
                              </Button>
                            ))}
                          </Space>
                        </Col>
                        <Col xs={12} sm={6}>
                          <Form.Item
                            name="cooldown_rest_minutes"
                            label="休息时长"
                            tooltip="灭屏等待，便于手机降温"
                          >
                            <InputNumber min={1} max={120} step={1} addonAfter="分钟" style={{ width: '100%' }} />
                          </Form.Item>
                        </Col>
                        <Col span={24}>
                          <div style={{ color: '#1677ff', fontSize: 12, marginBottom: 8 }}>
                            当前：每完成 {getFieldValue('cooldown_every_channels') ?? 10} 个信道的全部场景后，
                            下一信道开始前灭屏休息 {getFieldValue('cooldown_rest_minutes') ?? 5} 分钟
                          </div>
                        </Col>
                      </>
                    ) : (
                      <Col span={24}>
                        <div style={{ color: '#999', fontSize: 12, marginBottom: 8 }}>
                          未启用：WiFi 矩阵测试将不在信道之间插入休息。
                        </div>
                      </Col>
                    )
                  )}
                </Form.Item>
              </Row>
            </Card>
          </Col>
        </Row>

        <Row gutter={[8, 8]} style={{ marginTop: 8 }}>
          <Col xs={24}>
            <Card title="频段与信道（WiFi）" size="small">
              <div style={{ maxHeight: 420, overflow: 'auto', marginBottom: 8 }}>
                <Space size={8} style={{ marginBottom: 10 }}>
                  <Button
                    size="small"
                    disabled={testRunning}
                    onClick={() => {
                      setChannelMode('scan');
                      setSelectedWifiChannels(defaultWifiChannelSelection('scan'));
                    }}
                  >
                    全选扫频信道
                  </Button>
                  <Button
                    size="small"
                    disabled={testRunning}
                    onClick={() => setSelectedWifiChannels({
                      '802.11a': [],
                      '802.11b': [],
                      '802.11g': [],
                    })}
                  >
                    清空全部
                  </Button>
                </Space>
                {WIFI_STANDARDS.map((std) => {
                  const selected = selectedWifiChannels[std.id] ?? [];
                  return (
                    <div
                      key={std.id}
                      style={{
                        marginBottom: 12,
                        paddingBottom: 10,
                        borderBottom: '1px solid #f0f0f0',
                      }}
                    >
                      <Space size={8} style={{ marginBottom: 6 }} wrap>
                        <span style={{ fontWeight: 600, fontSize: 14 }}>{std.label}</span>
                        <Tag color={std.band === '5GHz' ? 'blue' : 'green'}>{std.band}</Tag>
                        <Button
                          size="small"
                          disabled={testRunning}
                          onClick={() => setWifiStandardChannels(std.id, [...std.allChannels])}
                        >
                          全选
                        </Button>
                        <Button
                          size="small"
                          disabled={testRunning || techMode !== 'WIFI' || selected.length === 0}
                          onClick={() => setWifiStandardChannels(std.id, [])}
                        >
                          清空
                        </Button>
                      </Space>
                      <Checkbox.Group
                        value={selected}
                        onChange={(v) => setWifiStandardChannels(std.id, v as number[])}
                        style={{
                          display: 'grid',
                          gridTemplateColumns: 'repeat(auto-fill, minmax(52px, 1fr))',
                          columnGap: 6,
                          rowGap: 6,
                          width: '100%',
                        }}
                      >
                        {std.allChannels.map((ch) => (
                          <Checkbox
                            key={`${std.id}-${ch}`}
                            value={ch}
                            style={{ marginInlineStart: 0 }}
                          >
                            {ch}
                          </Checkbox>
                        ))}
                      </Checkbox.Group>
                    </div>
                  );
                })}
              </div>
              <Row gutter={8} align="middle">
                <Col flex="none">
                  <Space size="middle">
                    <Checkbox
                      checked={channelMode === 'scan'}
                      onChange={(e) => handleChannelModeToggle('scan', e.target.checked)}
                    >
                      扫频
                    </Checkbox>
                    <Checkbox
                      checked={channelMode === 'custom'}
                      onChange={(e) => handleChannelModeToggle('custom', e.target.checked)}
                    >
                      自由选择信道
                    </Checkbox>
                  </Space>
                </Col>
              </Row>
            </Card>
          </Col>

          <Col xs={24} style={{ display: 'none' }}>
            <Card
              title="测试场景"
              size="small"
              extra={(
                <Space size={4}>
                  <Button size="small" onClick={() => setAllScenarios(true)}>
                    全选
                  </Button>
                  <Button size="small" onClick={() => setAllScenarios(false)}>
                    全部取消
                  </Button>
                  <Button size="small" icon={<PlayCircleOutlined />} onClick={handleScenarioDebug} loading={scenarioDebugging}>
                    调试
                  </Button>
                  <Button size="small" danger onClick={handleScenarioStop} loading={scenarioStopping}>
                    停止
                  </Button>
                </Space>
              )}
            >
              <Row gutter={[4, 0]}>
                {APK_SCENARIOS.map(({ id, label }) => (
                  <Col xs={12} sm={8} md={6} key={id}>
                    <Form.Item name={`include_${id}`} valuePropName="checked" style={{ marginBottom: 4 }}>
                      <Checkbox style={{ fontSize: 12 }}>{label}</Checkbox>
                    </Form.Item>
                  </Col>
                ))}
              </Row>
            </Card>
          </Col>
        </Row>

        <ExportPathPicker style={{ marginTop: 16 }} />

        <Space wrap style={{ marginTop: 16 }}>
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleStart} loading={starting} disabled={testRunning}>
            开始测试
          </Button>
          <Button
            icon={runPaused ? <CaretRightOutlined /> : <PauseCircleOutlined />}
            onClick={handlePauseOrContinueTest}
            loading={pausingRun}
            disabled={!scenarioRunId || scenarioRunStatus !== 'running'}
          >
            {runPaused ? '继续测试' : '暂停测试'}
          </Button>
          <Button
            danger
            icon={<StopOutlined />}
            onClick={handleStopTest}
            loading={stoppingRun}
            disabled={!scenarioRunId || scenarioRunStatus !== 'running'}
          >
            停止测试
          </Button>
          <Button icon={<DownloadOutlined />} onClick={exportScenarioRun} disabled={!scenarioRunId}>
            导出 Excel
          </Button>
          <Button icon={<SaveOutlined />}>保存计划</Button>
          {scenarioRunId && (
            <span style={{ color: '#666', fontSize: 12 }}>
              批次 {scenarioRunId.slice(0, 8)} · {runPaused ? '已暂停' : (scenarioRunStatus || 'running')}
            </span>
          )}
        </Space>

        {scenarioRunId && (
          <Card
            title="实时最终灵敏度汇总"
            size="small"
            style={{ marginTop: 12 }}
          >
            <Table<LiveSensitivityRow>
              size="small"
              pagination={false}
              dataSource={liveSensitivityRows}
              scroll={{ x: 600 + liveSensitivityScenarios.length * 240 }}
              columns={[
                { title: 'band', dataIndex: 'band', width: 100 },
                { title: 'dl_channel', dataIndex: 'dlChannel', width: 120 },
                ...liveSensitivityScenarios.flatMap((scenario) => {
                  const scenarioColumn = {
                    title: scenario,
                    dataIndex: scenario,
                    width: 140,
                    render: (value?: number) => value === undefined ? '-' : value.toFixed(2),
                  };
                  if (differenceBaselineScenario(scenario) === null) {
                    return [scenarioColumn];
                  }
                  return [
                    scenarioColumn,
                    {
                      title: differenceColumnTitle(scenario),
                      dataIndex: `${scenario}_difference`,
                      width: 180,
                      render: (value?: number) => value === undefined ? '-' : value.toFixed(2),
                    },
                  ];
                }),
              ]}
            />
          </Card>
        )}

        {scenarioRunId && (
          <Card
            title="实时灵敏度过程日志"
            size="small"
            style={{ marginTop: 12 }}
            extra={(
              <span style={{ color: runPaused ? '#fa8c16' : '#666' }}>
                {runPaused ? '日志已冻结（暂停中）' : `已显示 ${liveLogRows.length} 条`}
              </span>
            )}
          >
            <div ref={liveLogContainer} style={{ maxHeight: 420, overflow: 'auto' }}>
              <Table<LiveLogRow>
                size="small"
                pagination={false}
                dataSource={liveLogRows}
                scroll={{ x: 1700 }}
                columns={[
                  {
                    title: '系统时间',
                    dataIndex: 'systemTime',
                    width: 190,
                    render: (value: string) => formatPlatformLocalTime(value),
                  },
                  {
                    title: '类型',
                    dataIndex: 'logType',
                    width: 100,
                    render: (value: LiveLogRow['logType']) => (
                      <Tag color={value === 'search_log' ? 'blue' : 'purple'}>{value}</Tag>
                    ),
                  },
                  { title: '场景', dataIndex: 'scenario', width: 130, render: (value: string) => value || '-' },
                  { title: 'Task', dataIndex: 'taskId', width: 80, render: (value?: number) => value ?? '-' },
                  { title: 'Band', dataIndex: 'band', width: 80, render: (value: string) => value || '-' },
                  { title: 'DL Channel', dataIndex: 'dlChannel', width: 105, render: (value: string | number) => value || '-' },
                  { title: 'UL Channel', dataIndex: 'ulChannel', width: 105, render: (value?: string | number) => value || '-' },
                  { title: 'DL 频点(MHz)', dataIndex: 'dlFreqMhz', width: 120, render: (value?: number) => value === undefined ? '-' : value.toFixed(3) },
                  { title: 'UL 频点(MHz)', dataIndex: 'ulFreqMhz', width: 120, render: (value?: number) => value === undefined ? '-' : value.toFixed(3) },
                  { title: 'Seq', dataIndex: 'seq', width: 70, render: (value?: number) => value ?? '-' },
                  { title: '功率 (dBm)', dataIndex: 'powerDbm', width: 110, render: (value?: number) => value ?? '-' },
                  {
                    title: 'BLER',
                    dataIndex: 'bler',
                    width: 90,
                    render: (value?: number) => value === undefined ? '-' : `${(value * 100).toFixed(2)}%`,
                  },
                  { title: '阶段', dataIndex: 'stage', width: 100, render: (value: string) => value || '-' },
                  { title: 'TX Power (dBm)', dataIndex: 'txPowerDbm', width: 130, render: (value?: number) => value ?? '-' },
                  { title: 'RSRP', dataIndex: 'rsrpReport', width: 90, render: (value?: number) => value ?? '-' },
                  {
                    title: '链路中断',
                    dataIndex: 'linkLost',
                    width: 100,
                    render: (value?: boolean) => value === undefined ? '-' : value ? <Tag color="red">是</Tag> : <Tag color="green">否</Tag>,
                  },
                  {
                    title: '精扫确认',
                    dataIndex: 'fineDebounced',
                    width: 110,
                    render: (value?: boolean) => value === undefined ? '-' : value ? '是' : '否',
                  },
                  { title: '事件分类', dataIndex: 'eventCategory', width: 110, render: (value: string) => value || '-' },
                  { title: '等级', dataIndex: 'eventLevel', width: 90, render: (value: string) => value || '-' },
                  { title: '消息', dataIndex: 'message', width: 260, render: (value: string) => value || '-' },
                  { title: '详情', dataIndex: 'details', width: 300, render: (value: string) => value || '-' },
                ]}
              />
            </div>
          </Card>
        )}
      </Form>
    </div>
  );
}
