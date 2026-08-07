import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { Card, Collapse, Descriptions, Form, Select, Button, message, Space, Tabs, Checkbox, Row, Col, Input, InputNumber, Radio, Tooltip, Table, Tag, Steps } from 'antd';
import { ApiOutlined, CaretRightOutlined, DisconnectOutlined, DownloadOutlined, PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined, SaveOutlined, StopOutlined } from '@ant-design/icons';
import api from '../api/client';
import { downloadSensitivityExport } from '../lib/downloadSensitivityExport';
import { formatPlatformLocalTime } from '../lib/formatPlatformTime';
import { differenceBaselineScenario, differenceColumnTitle } from '../lib/scenarioDifference';
import {
  capLiveLogRows,
  createLiveLogPollCaches,
  LIVE_LOG_POLL_MS,
  resetLiveLogPollCaches,
  syncIncrementalRunEvents,
  syncIncrementalSearchLogs,
} from '../lib/liveLogPoll';
import {
  clearActiveLabRunId,
  readActiveLabRunId,
  saveActiveLabRunId,
} from '../lib/activeLabRun';
import ExportPathPicker from '../components/ExportPathPicker';
import { useConfigTestPageLock } from '../hooks/useConfigTestPageLock';

const ALL_NR_BANDS = ['N1','N2','N3','N5','N7','N8','N12','N20','N25','N26','N28','N66','N38','N40','N41','N77','N78','N79'];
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

const LAB_TRANSPORT_HOST_KEY = 'lab.instrument_host';
const LAB_TRANSPORT_PORT_KEY = 'lab.instrument_port';

function readRememberedTransport(): { host?: string; port?: number } {
  try {
    const host = String(localStorage.getItem(LAB_TRANSPORT_HOST_KEY) || '').trim();
    const portRaw = localStorage.getItem(LAB_TRANSPORT_PORT_KEY);
    const portNum = portRaw == null || portRaw === '' ? NaN : Number(portRaw);
    return {
      host: host || undefined,
      port: portNum === 56001 || portNum === 56002 ? portNum : undefined,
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
    if (port === 56001 || port === 56002) {
      localStorage.setItem(LAB_TRANSPORT_PORT_KEY, String(port));
    }
  } catch {
    // ignore quota / private mode
  }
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

type ChannelMode = 'scan' | 'top3';
type TechMode = 'LTE' | 'WCDMA' | 'GSM' | 'NR' | 'WIFI';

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

export default function TestConfig() {
  const [devices, setDevices] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [techMode, setTechMode] = useState<TechMode>('LTE');
  const [selectedLte, setSelectedLte] = useState<string[]>(['B3']);
  const [lteBandIndex, setLteBandIndex] = useState<BandIndexItem[]>([]);
  const [selectedWcdma, setSelectedWcdma] = useState<string[]>([]);
  const [wcdmaBandIndex, setWcdmaBandIndex] = useState<BandIndexItem[]>([]);
  const [selectedGsm, setSelectedGsm] = useState<string[]>([]);
  const [gsmBandIndex, setGsmBandIndex] = useState<BandIndexItem[]>([]);
  const [selectedNr, setSelectedNr] = useState<string[]>(['N78']);
  const [channelMode, setChannelMode] = useState<ChannelMode | null>(null);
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
  const [labSteps, setLabSteps] = useState<LabStep[]>([]);
  const [wcdmaLabSteps, setWcdmaLabSteps] = useState<LabStep[]>([]);
  const [gsmLabSteps, setGsmLabSteps] = useState<LabStep[]>([]);
  const [labConnected, setLabConnected] = useState(false);
  const [labHost, setLabHost] = useState('');
  const [labRunning, setLabRunning] = useState(false);
  const [labCurrentStep, setLabCurrentStep] = useState(0);
  const [labLogs, setLabLogs] = useState<LabLogRow[]>([]);
  const [debugCollapseKeys, setDebugCollapseKeys] = useState<string[]>(['lte-step-debug']);
  const [labPreview, setLabPreview] = useState<any>(null);
  const [labPreviewLoading, setLabPreviewLoading] = useState(false);
  const scenarioPollTimer = useRef<number>();
  const autoExportedRunRef = useRef<string | null>(null);
  const reconnectAttemptedRef = useRef(false);
  const liveLogCachesRef = useRef(createLiveLogPollCaches());
  const liveLogContainer = useRef<HTMLDivElement>(null);
  const [form] = Form.useForm();
  const testRunning = scenarioRunStatus === 'running';
  useConfigTestPageLock('/config', testRunning, starting, scenarioRunId);

  useEffect(() => {
    Promise.all([
      api.get('/devices/'),
      api.get('/instruments/'),
      api.get('/lab/steps', { params: { technology: 'LTE' } }),
      api.get('/lab/steps', { params: { technology: 'WCDMA' } }),
      api.get('/lab/steps', { params: { technology: 'GSM' } }),
      api.get('/lab/band-index', { params: { technology: 'LTE' } }),
      api.get('/lab/band-index', { params: { technology: 'WCDMA' } }),
      api.get('/lab/band-index', { params: { technology: 'GSM' } }),
    ]).then(([d, i, lteStepRes, wcdmaStepRes, gsmStepRes, lteIndexRes, wcdmaIndexRes, gsmIndexRes]) => {
      setDevices(d.data);
      setInstruments(i.data);
      setLabSteps(lteStepRes.data || []);
      setWcdmaLabSteps(wcdmaStepRes.data || []);
      setGsmLabSteps(gsmStepRes.data || []);
      const first = i.data[0];
      if (first) {
        const remembered = readRememberedTransport();
        form.setFieldsValue({
          callbox_name: first.name,
          instrument_host: remembered.host || first.transport?.host || '',
          instrument_port: remembered.port
            ?? (first.transport?.port === 56002 ? 56002 : 56001),
        });
      }
      const lteBands: BandIndexItem[] = lteIndexRes.data?.bands || [];
      setLteBandIndex(lteBands);
      if (lteBands.length && !lteBands.some((item) => item.band === 'B3')) {
        setSelectedLte([lteBands[0].band]);
      }
      const wcdmaBands: BandIndexItem[] = wcdmaIndexRes.data?.bands || [];
      setWcdmaBandIndex(wcdmaBands);
      if (wcdmaBands.length) {
        // WCDMA 矩阵默认全开 Excel 频段（仅 top3，无扫频）
        setSelectedWcdma(wcdmaBands.map((item) => item.band));
      }
      const gsmBands: BandIndexItem[] = gsmIndexRes.data?.bands || [];
      setGsmBandIndex(gsmBands);
      if (gsmBands.length) {
        // 四频默认全选：GSM850 / GSM900 / GSM1800 / GSM1900
        setSelectedGsm(gsmBands.map((item) => item.band));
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
    form.getFieldValue('callbox_name') || instruments[0]?.name || 'mt8821_lte'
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
        ?? (inst.transport.port === 56002 ? 56002 : 56001),
    });
  };

  const connectLabInstrument = async () => {
    const host = String(form.getFieldValue('instrument_host') || '').trim();
    if (!host) {
      message.warning('请输入仪表 IP');
      return;
    }
    rememberTransport(host, form.getFieldValue('instrument_port'));
    if (techMode === 'WCDMA') {
      const connectStep = wcdmaLabSteps.find((step) => step.id === 'connect')
        || { id: 'connect', title: 'W0 连接', description: 'TCP 连接' };
      await runLabStepFor(connectStep, 0, 'WCDMA');
      return;
    }
    if (techMode === 'GSM') {
      const connectStep = gsmLabSteps.find((step) => step.id === 'connect')
        || { id: 'connect', title: 'G0 连接', description: 'TCP 连接' };
      await runLabStepFor(connectStep, 0, 'GSM');
      return;
    }
    if (techMode !== 'LTE') {
      message.warning(`当前制式 ${techMode} 暂未接入仪表连接，请先选 LTE / WCDMA / GSM`);
      return;
    }
    const connectStep = labSteps.find((step) => step.id === 'connect');
    if (connectStep) {
      await runLabStepFor(connectStep, 0, 'LTE');
    }
  };

  const labPayload = () => {
    const values = form.getFieldsValue(true);
    const isWcdma = techMode === 'WCDMA';
    const isGsm = techMode === 'GSM';
    const band = (
      techMode === 'LTE' ? selectedLte[0]
        : techMode === 'WCDMA' ? 'B1'
          : techMode === 'GSM' ? 'GSM850'
            : selectedNr[0]
    );
    return {
      technology: isWcdma ? 'WCDMA' : (isGsm ? 'GSM' : 'LTE'),
      band: band || (isWcdma ? 'B1' : (isGsm ? 'GSM850' : 'B3')),
      dl_channel: isWcdma ? 10700 : (isGsm ? 128 : undefined),
      ul_channel: isWcdma ? 9750 : (isGsm ? 128 : undefined),
      test_loop_mode: values.wcdma_test_loop || 'MODE1',
      instrument: {
        output_level_dbm: values.registration_power ?? -55,
        ext_loss: {
          ul_db: values.ul_loss_db ?? 25,
          dl_db: values.dl_loss_db ?? 25,
        },
        transport_host: String(values.instrument_host || '').trim() || undefined,
        transport_port: values.instrument_port ?? 56001,
      },
      timeout_s: 5,
      wait_registration_s: 45,
      measurements_per_step: isWcdma
        ? (values.wcdma_ber_sample ?? 10000)
        : (isGsm ? (values.gsm_ber_sample ?? 10000) : (values.subframes ?? 200)),
      target_bler: isWcdma
        ? (values.wcdma_target_ber ?? 0.001)
        : (isGsm ? (values.gsm_target_ber ?? 0.024) : (values.target_bler ?? 0.05)),
      debounce_repeat_count: (isWcdma || isGsm)
        ? (values.debounce_repeat_count ?? 1)
        : (values.debounce_repeat_count ?? 3),
      sweep_start_dbm: values.power_start ?? -80,
      sweep_step_db: values.power_step ?? 1,
      sweep_stop_dbm: values.power_stop ?? -110,
      phone_serial: values.phone_serial || '',
    };
  };

  const loadLabPreview = async () => {
    const values = form.getFieldsValue(true);
    const band = (
      techMode === 'LTE' ? selectedLte[0]
        : techMode === 'WCDMA' ? selectedWcdma[0]
          : techMode === 'GSM' ? selectedGsm[0]
            : selectedNr[0]
    );
    setLabPreviewLoading(true);
    try {
      const response = await api.get(`/lab/${selectedInstrumentId()}/preview`, {
        params: {
          band: band || 'B3',
          output_level_dbm: values.registration_power ?? -55,
          ext_loss_ul_db: values.ul_loss_db ?? 25,
          ext_loss_dl_db: values.dl_loss_db ?? 25,
        },
      });
      setLabPreview(response.data);
    } catch (error: any) {
      message.error(error?.response?.data?.detail || '读取将下发配置失败');
    } finally {
      setLabPreviewLoading(false);
    }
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
          instrument_port: port === 56002 ? 56002 : 56001,
        });
        rememberTransport(host, port === 56002 ? 56002 : 56001);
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

  const activeBandIndex = (
    techMode === 'LTE' ? lteBandIndex
      : techMode === 'WCDMA' ? wcdmaBandIndex
        : techMode === 'GSM' ? gsmBandIndex
          : []
  );

  const selectedBandsForTech = (
    techMode === 'LTE' ? selectedLte
      : techMode === 'WCDMA' ? selectedWcdma
        : techMode === 'GSM' ? selectedGsm
          : []
  );

  const estimateChannelCount = useCallback((bands: string[], mode: ChannelMode | null, index: BandIndexItem[]) => {
    if (!mode) return 0;
    return bands.reduce((total, bandName) => {
      const entry = index.find((item) => item.band === bandName);
      if (!entry) return total;
      if (mode === 'top3') {
        return total + Number(entry.channel_count_top3 ?? entry.channels.length);
      }
      if (typeof entry.channel_count_scan === 'number') {
        return total + entry.channel_count_scan;
      }
      const start = Number(entry.ul_start ?? entry.channels[0]?.ul_channel);
      const end = Number(entry.ul_end ?? entry.channels[entry.channels.length - 1]?.ul_channel);
      const step = Number(entry.scan_step || (Number(entry.bandwidth_mhz) <= 5 ? 50 : 100));
      if (!Number.isFinite(start) || !Number.isFinite(end) || step <= 0) return total;
      // GSM900 / E-GSM 回绕：Low>=975 且 High<=124
      if ((bandName === 'GSM900' || bandName === 'E-GSM') && start >= 975 && end <= 124) {
        const first = [];
        for (let ch = start; ch <= 1023; ch += step) first.push(ch);
        const second = [];
        for (let ch = 0; ch <= end; ch += step) second.push(ch);
        const set = new Set([...first, ...second, end]);
        return total + set.size;
      }
      const lo = Math.min(start, end);
      const hi = Math.max(start, end);
      let count = Math.floor((hi - lo) / step) + 1;
      if (lo + (count - 1) * step !== hi) count += 1;
      return total + count;
    }, 0);
  }, []);

  const handleTechModeChange = (next: TechMode) => {
    setTechMode(next);
    if (next === 'WCDMA') {
      setChannelMode('top3');
      setDebugCollapseKeys(['wcdma-step-debug', 'step-log']);
      form.setFieldsValue({
        debounce_repeat_count: 1,
        ...Object.fromEntries(DEFAULT_APK_SCENARIOS.map((id) => [`include_${id}`, true])),
      });
      if (wcdmaBandIndex.length) {
        setSelectedWcdma(wcdmaBandIndex.map((item) => item.band));
      }
      const wcdmaInst = instruments.find((item: any) => String(item.name || '').toLowerCase().includes('wcdma'));
      if (wcdmaInst) {
        form.setFieldsValue({ callbox_name: wcdmaInst.name });
        applyInstrumentTransportDefaults(wcdmaInst.name);
      }
    } else if (next === 'LTE') {
      setChannelMode(null);
      setDebugCollapseKeys(['lte-step-debug', 'step-log']);
      form.setFieldsValue({ debounce_repeat_count: 3 });
      const lteInst = instruments.find((item: any) => {
        const name = String(item.name || '').toLowerCase();
        return name.includes('mt8821') && name.includes('lte');
      });
      if (lteInst) {
        form.setFieldsValue({ callbox_name: lteInst.name });
        applyInstrumentTransportDefaults(lteInst.name);
      }
    } else if (next === 'GSM') {
      setChannelMode('top3');
      setDebugCollapseKeys(['gsm-step-debug', 'step-log']);
      form.setFieldsValue({
        debounce_repeat_count: 1,
        registration_power: -55,
        power_start: -80,
        power_stop: -110,
        power_step: 1,
        gsm_ber_sample: 10000,
        gsm_target_ber: 0.024,
      });
      if (gsmBandIndex.length) {
        setSelectedGsm(gsmBandIndex.map((item) => item.band));
      }
      const gsmInst = instruments.find((item: any) => {
        const name = String(item.name || item.id || '').toLowerCase();
        return name.includes('gsm') || name.includes('mt8821_gsm');
      });
      if (gsmInst) {
        form.setFieldsValue({ callbox_name: gsmInst.name });
        applyInstrumentTransportDefaults(gsmInst.name);
      }
    } else {
      setChannelMode(null);
    }
  };

  const runLabStepFor = async (step: LabStep, index: number, technology: 'LTE' | 'WCDMA' | 'GSM') => {
    // 点分步按钮时同步切换整页测试界面（频段 Tab / 专用参数 / 折叠面板）
    if (technology === 'WCDMA' && techMode !== 'WCDMA') {
      handleTechModeChange('WCDMA');
    } else if (technology === 'LTE' && techMode !== 'LTE') {
      handleTechModeChange('LTE');
    } else if (technology === 'GSM' && techMode !== 'GSM') {
      handleTechModeChange('GSM');
    }
    let instrumentId = selectedInstrumentId();
    if (technology === 'WCDMA') {
      const wcdmaInst = instruments.find((item: any) => {
        const name = String(item.name || item.id || '').toLowerCase();
        return name.includes('wcdma') || name.includes('mt8821_wcdma');
      });
      if (wcdmaInst) {
        instrumentId = wcdmaInst.name || wcdmaInst.id;
        // 只切 profile，不覆盖用户已输入的 IP/端口
        form.setFieldsValue({ callbox_name: instrumentId });
      } else {
        message.warning('未找到 MT8821 (WCDMA) 仪表配置，请先在「仪表」中选择 WCDMA profile');
      }
    } else if (technology === 'GSM') {
      const gsmInst = instruments.find((item: any) => {
        const name = String(item.name || item.id || '').toLowerCase();
        return name.includes('gsm') || name.includes('mt8821_gsm');
      });
      if (gsmInst) {
        instrumentId = gsmInst.name || gsmInst.id;
        form.setFieldsValue({ callbox_name: instrumentId });
      } else {
        message.warning('未找到 MT8821 (GSM) 仪表配置，请先在「仪表」中选择 GSM profile');
      }
    } else if (technology === 'LTE') {
      const lteInst = instruments.find((item: any) => {
        const name = String(item.name || item.id || '').toLowerCase();
        return name.includes('mt8821') && name.includes('lte');
      });
      if (lteInst) {
        instrumentId = lteInst.name || lteInst.id;
        form.setFieldsValue({ callbox_name: instrumentId });
      }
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
        technology,
        ...(technology === 'WCDMA'
          ? { band: 'B1', dl_channel: 10700, ul_channel: 9750 }
          : technology === 'GSM'
            ? { band: 'GSM850', dl_channel: 128, ul_channel: 128 }
            : {}),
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
            ok: result.ok !== false,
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
      if (step.id === 'connect') {
        setLabConnected(Boolean(response.data.connected));
        const host = response.data.host;
        const port = response.data.port;
        setLabHost(host ? `${host}:${port}` : '');
        if (host) {
          form.setFieldsValue({
            instrument_host: host,
            instrument_port: port === 56002 ? 56002 : 56001,
          });
          rememberTransport(host, port === 56002 ? 56002 : 56001);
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

  const runLabStep = async (step: LabStep, index: number) => {
    await runLabStepFor(step, index, 'LTE');
  };

  const handleChannelModeToggle = (mode: ChannelMode, checked: boolean) => {
    if (techMode === 'WCDMA' && mode === 'scan') {
      return;
    }
    if (checked) {
      setChannelMode(mode);
      return;
    }
    setChannelMode((current) => (current === mode ? null : current));
  };

  const handleStart = async () => {
    setStarting(true);
    try {
      const values = await form.validateFields();
      if (techMode !== 'LTE' && techMode !== 'WCDMA' && techMode !== 'GSM') {
        message.error('矩阵探底当前仅支持 LTE / WCDMA / GSM（MT8821）');
        return;
      }
      const selectedBands = selectedBandsForTech;
      if (selectedBands.length < 1) {
        message.error(`请至少选择一个 ${techMode} 频段`);
        return;
      }
      if (techMode === 'WCDMA') {
        if (channelMode !== 'top3') {
          message.error('WCDMA 仅支持 3 信道测试');
          return;
        }
      } else if (channelMode !== 'scan' && channelMode !== 'top3') {
        message.error('请选择“扫频测试”或“3 信道测试”（二者互斥，必须选一个）');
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

      const isWcdma = techMode === 'WCDMA';
      const isGsm = techMode === 'GSM';
      let callboxName = values.callbox_name;
      if (isWcdma) {
        const wcdmaInst = instruments.find((item: any) => {
          const name = String(item.name || item.id || '').toLowerCase();
          return name.includes('wcdma') || name.includes('mt8821_wcdma');
        });
        if (wcdmaInst) {
          callboxName = wcdmaInst.name || wcdmaInst.id;
          form.setFieldsValue({ callbox_name: callboxName });
        }
      } else if (isGsm) {
        const gsmInst = instruments.find((item: any) => {
          const name = String(item.name || item.id || '').toLowerCase();
          return name.includes('gsm') || name.includes('mt8821_gsm');
        });
        if (gsmInst) {
          callboxName = gsmInst.name || gsmInst.id;
          form.setFieldsValue({ callbox_name: callboxName });
        }
      }

      const res = await api.post(`/lab/${callboxName}/matrix-channel-batch`, {
        technology: techMode,
        bands: selectedBands,
        channel_mode: channelMode,
        phone_serial: values.phone_serial,
        instrument: {
          output_level_dbm: values.registration_power,
          ext_loss: {
            ul_db: values.ul_loss_db,
            dl_db: values.dl_loss_db,
          },
        },
        target_bler: isWcdma
          ? (values.wcdma_target_ber ?? 0.001)
          : isGsm
            ? (values.gsm_target_ber ?? 0.024)
            : values.target_bler,
        sweep_start_dbm: values.power_start,
        sweep_stop_dbm: values.power_stop,
        sweep_step_db: values.power_step,
        inter_scenario_start_offset_db: values.inter_scenario_start_offset_db ?? 10,
        inter_scenario_start_bump_max: values.inter_scenario_start_bump_max ?? 3,
        cooldown_enabled: Boolean(values.cooldown_enabled),
        cooldown_every_channels: values.cooldown_every_channels ?? 10,
        cooldown_rest_minutes: values.cooldown_rest_minutes ?? 5,
        measurements_per_step: isWcdma
          ? (values.wcdma_ber_sample ?? 10000)
          : isGsm
            ? (values.gsm_ber_sample ?? 10000)
            : values.subframes,
        debounce_repeat_count: (isWcdma || isGsm) ? (values.debounce_repeat_count ?? 1) : values.debounce_repeat_count,
        wait_registration_s: 60,
        iterations: values.iterations,
        stabilisation_delay_s: values.stab_delay,
        recovery_profile: values.recovery_profile,
        test_loop_mode: isWcdma ? (values.wcdma_test_loop ?? 'MODE1') : 'MODE1',
        scenarios,
      });
      setScenarioRunId(res.data.test_run_id);
      saveActiveLabRunId(res.data.test_run_id);
      setScenarioRunStatus('running');
      setRunPaused(false);
      resetLiveLogPollCaches(liveLogCachesRef.current);
      setLiveLogRows([]);
      setLiveSensitivityRows([]);
      setLiveSensitivityScenarios([]);
      message.success(
        `矩阵批次已启动：${res.data.test_run_id.slice(0, 8)}（${res.data.task_count} 个任务）${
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
    pointCache: Map<number, any[]>,
    events: any[],
  ): LiveLogRow[] => {
    const rows: LiveLogRow[] = [];
    tasks.forEach((task) => {
      const points = pointCache.get(task.id) || [];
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
    return capLiveLogRows(rows);
  };

  const refreshLiveLogsForRun = async (runId: string) => {
    const statusRes = await api.get(`/lab/runs/${runId}/status`);
    const tasks = statusRes.data.tasks || [];
    const caches = liveLogCachesRef.current;
    await syncIncrementalSearchLogs(api, tasks, caches.points);
    await syncIncrementalRunEvents(api, runId, caches);
    const taskById = new Map<number, any>(tasks.map((task: any) => [task.id, task]));
    return buildLiveLogRows(tasks, taskById, caches.points, caches.events);
  };

  const pollScenarioRun = (runId: string) => {
    if (scenarioPollTimer.current !== undefined) {
      window.clearInterval(scenarioPollTimer.current);
    }

    const refresh = async () => {
      try {
        const [statusRes, resultsRes, controlRes] = await Promise.all([
          api.get(`/lab/runs/${runId}/status`),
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
        const caches = liveLogCachesRef.current;
        await syncIncrementalSearchLogs(api, tasks, caches.points);
        await syncIncrementalRunEvents(api, runId, caches);
        const rows = buildLiveLogRows(
          tasks,
          taskById,
          caches.points,
          caches.events,
        );
        if (!paused) {
          setLiveLogRows(rows);
        }

        const scenarios = Array.from(
          new Set<string>(tasks.map((task: any) => String(task.scenario))),
        );
        const summaryByChannel = new Map<string, LiveSensitivityRow>();
        tasks.forEach((task: any) => {
          const points = caches.points.get(task.id) || [];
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
              summary[task.scenario] = Number(lastAlgoPoint.sensitivity_dbm);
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
    scenarioPollTimer.current = window.setInterval(() => { void refresh(); }, LIVE_LOG_POLL_MS);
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
        saveActiveLabRunId(active.test_run_id);
        setScenarioRunId(active.test_run_id);
        setScenarioRunStatus(String(active.status || 'running'));
        setRunPaused(Boolean(active.paused));
        message.info(`已恢复连接进行中的批次 ${String(active.test_run_id).slice(0, 8)}…`);
        pollScenarioRun(active.test_run_id);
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
      // SQLite 的 run.status=running 可在强制退出后遗留，不能据此锁定配置页。
      // 仅后端仍持有真实 batch task 时才恢复“运行中”UI。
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
      // 启动时后端未就绪或尚无活动批次，忽略即可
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
    <div className="test-config-page" style={{ maxWidth: 1680, margin: '0 auto' }}>
      <h2 style={{ margin: '0 0 8px' }}>测试配置</h2>
      <Form form={form} layout="vertical" size="small" disabled={testRunning} initialValues={{
        callbox_name: instruments[0]?.name,
        phone_serial: devices[0]?.serial,
        target_bler: 0.05, stab_delay: 3, iterations: 1,
        recovery_profile: 'default',
        power_start: -80, power_stop: -110, power_step: 1,
        inter_scenario_start_offset_db: 10,
        inter_scenario_start_bump_max: 3,
        cooldown_enabled: false,
        cooldown_every_channels: 10,
        cooldown_rest_minutes: 5,
        subframes: 200, debounce_repeat_count: 3,
        wcdma_target_ber: 0.001,
        wcdma_ber_sample: 10000,
        wcdma_test_loop: 'MODE1',
        gsm_target_ber: 0.024,
        gsm_ber_sample: 10000,
        registration_power: -55, ul_loss_db: 25, dl_loss_db: 25,
        instrument_host: '', instrument_port: 56001,
        ...Object.fromEntries(DEFAULT_APK_SCENARIOS.map((id) => [`include_${id}`, true])),
      }}>
        <Card
          title={(
            <Space size="middle" wrap>
              <span>仪表连接与分步调试</span>
              <Radio.Group
                size="small"
                value={techMode === 'WCDMA' || techMode === 'GSM' || techMode === 'LTE' ? techMode : 'LTE'}
                optionType="button"
                buttonStyle="solid"
                onChange={(e) => handleTechModeChange(e.target.value)}
              >
                <Radio.Button value="LTE">LTE</Radio.Button>
                <Radio.Button value="WCDMA">WCDMA</Radio.Button>
                <Radio.Button value="GSM">GSM</Radio.Button>
              </Radio.Group>
              <Tag color={techMode === 'WCDMA' ? 'blue' : (techMode === 'GSM' ? 'orange' : 'green')}>
                当前连接制式：{techMode === 'WCDMA' ? 'WCDMA' : (techMode === 'GSM' ? 'GSM' : 'LTE')}
              </Tag>
            </Space>
          )}
          size="small"
          style={{ marginBottom: 8 }}
          bodyStyle={{ paddingTop: 8, paddingBottom: 8 }}
          extra={
            <Space wrap align="center" size="small">
              <Tooltip title="Raw Socket 目标 IP；会记住最近一次输入，刷新/切制式不回退">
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
              <Tooltip title="Phone1=56001，Phone2=56002">
                <Form.Item name="instrument_port" noStyle>
                  <Select
                    style={{ width: 88 }}
                    disabled={labConnected}
                    options={[
                      { value: 56001, label: '56001' },
                      { value: 56002, label: '56002' },
                    ]}
                    onChange={(port) => {
                      rememberTransport(form.getFieldValue('instrument_host'), port);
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
                    {`重连 (${techMode === 'WCDMA' ? 'WCDMA' : (techMode === 'GSM' ? 'GSM' : 'LTE')})`}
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
                  {`连接仪表 (${techMode === 'WCDMA' ? 'WCDMA' : (techMode === 'GSM' ? 'GSM' : 'LTE')})`}
                </Button>
              )}
            </Space>
          }
        >
          <div style={{ color: '#888', fontSize: 12, marginBottom: 6 }}>
            选择制式后连接仪表。
          </div>
          <Collapse
            className="instrument-debug-collapse"
            size="small"
            activeKey={debugCollapseKeys}
            onChange={(keys) => setDebugCollapseKeys(Array.isArray(keys) ? keys as string[] : [keys])}
            items={[
              {
                key: 'lte-step-debug',
                label: techMode === 'LTE'
                  ? '▶ LTE 分步调试（当前制式 · S0–S14）'
                  : 'LTE 分步调试（S0–S14）',
                children: (
                  <>
                    <Steps
                      size="small"
                      current={labCurrentStep}
                      items={labSteps.map((step, index) => ({
                        title: step.title,
                        description: step.description,
                        status: index < labCurrentStep ? 'finish' : index === labCurrentStep ? 'process' : 'wait',
                      }))}
                    />
                    <Space wrap size={[6, 6]} style={{ marginTop: 8 }}>
                      {labSteps.map((step, index) => (
                        <Button
                          key={step.id}
                          size="small"
                          icon={<PlayCircleOutlined />}
                          loading={labRunning}
                          onClick={() => void runLabStepFor(step, index, 'LTE')}
                        >
                          {step.title}
                        </Button>
                      ))}
                    </Space>
                  </>
                ),
              },
              {
                key: 'wcdma-step-debug',
                label: techMode === 'WCDMA'
                  ? '▶ WCDMA 分步调试（当前制式 · W0–W14，B1 Mid）'
                  : 'WCDMA 分步调试（W0–W14，固定 B1 Mid UL9750/DL10700）',
                children: (
                  <>
                    <div style={{ color: '#888', fontSize: 12, marginBottom: 8 }}>
                      请先选择仪表「MT8821 (WCDMA)」。目标 BER / 采样数 / Test Loop 见下方 WCDMA 专用参数。
                    </div>
                    <Steps
                      size="small"
                      current={labCurrentStep}
                      items={wcdmaLabSteps.map((step, index) => ({
                        title: step.title,
                        description: step.description,
                        status: index < labCurrentStep ? 'finish' : index === labCurrentStep ? 'process' : 'wait',
                      }))}
                    />
                    <Space wrap size={[6, 6]} style={{ marginTop: 8 }}>
                      {wcdmaLabSteps.map((step, index) => (
                        <Button
                          key={step.id}
                          size="small"
                          icon={<PlayCircleOutlined />}
                          loading={labRunning}
                          onClick={() => void runLabStepFor(step, index, 'WCDMA')}
                        >
                          {step.title}
                        </Button>
                      ))}
                    </Space>
                  </>
                ),
              },
              {
                key: 'gsm-step-debug',
                label: techMode === 'GSM'
                  ? '▶ GSM 分步调试（当前制式 · G0–G14，GSM850 CH128）'
                  : 'GSM 分步调试（G0–G14，固定 GSM850 ARFCN 128，OLVL=-55）',
                children: (
                  <>
                    <div style={{ marginBottom: 8, color: '#666', fontSize: 12 }}>
                      请先选择仪表「MT8821 (GSM)」。台面默认：线损 25、MSPWR 15、ILVLCTRL PCL、
                      LAC 003E、LOOPBACK ON、BER_MEASINPUT RF、LBTYPE FAST（C Fast,Burst）、BER_SAMPLE FAST=10000。
                      无白卡 SIM 步。顺序：G9 Loopback → G10 BER准备（Idle）→ G11 CALLSA → G12 接听 → G13/G14 只读。
                      G14 门限默认 2.4%。
                    </div>
                    <Space wrap>
                      {gsmLabSteps.map((step, index) => (
                        <Button
                          key={step.id}
                          size="small"
                          icon={<PlayCircleOutlined />}
                          loading={labRunning}
                          onClick={() => void runLabStepFor(step, index, 'GSM')}
                        >
                          {step.title}
                        </Button>
                      ))}
                    </Space>
                  </>
                ),
              },
              {
                key: 'step-log',
                label: 'SCPI 日志',
                children: (
                  <Table<LabLogRow>
                    size="small"
                    pagination={{ pageSize: 20, size: 'small', showSizeChanger: true, pageSizeOptions: [10, 20, 50, 100] }}
                    scroll={{ y: 320 }}
                    dataSource={labLogs}
                    locale={{ emptyText: '点击步骤模块后，在此显示 SCPI 命令与响应（W15/G15 会输出每点全过程）' }}
                    columns={[
                      { title: '时间', dataIndex: 'time', width: 80 },
                      { title: '步骤', dataIndex: 'stepTitle', width: 110 },
                      { title: 'SCPI', dataIndex: 'command', width: 200, ellipsis: true },
                      {
                        title: '响应',
                        dataIndex: 'response',
                        ellipsis: true,
                        render: (value: string, row: LabLogRow) => (
                          <Space size={4}>
                            <span style={{ color: row.ok ? undefined : '#cf1322' }}>{value}</span>
                            {row.registered === true && <Tag color="green">驻网</Tag>}
                            {row.registered === false && <Tag color="red">未驻网</Tag>}
                          </Space>
                        ),
                      },
                      {
                        title: '结果',
                        dataIndex: 'ok',
                        width: 60,
                        render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
                      },
                    ]}
                  />
                ),
              },
            ]}
          />
        </Card>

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
                        .filter((i: any) => {
                          const name = String(i.name || '').toLowerCase();
                          if (techMode === 'LTE' || techMode === 'WCDMA' || techMode === 'GSM') {
                            return name.includes('mt8821') || !name.includes('wifi');
                          }
                          if (techMode === 'NR') return name.includes('mt8000') || !name.includes('wifi');
                          return name.includes('cmw500') || name.includes('wifi');
                        })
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
                    <span style={{ color: '#888', fontSize: 12 }}>展开后点击刷新，查看 SIM、信道、带宽与线损。</span>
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
              <div style={{ color: '#666', fontSize: 12, marginBottom: 6 }}>灭屏为基准。</div>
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
            <Card title="灵敏度与扫功率参数" size="small" style={{ height: '100%' }}>
              <Row gutter={8}>
                <Col xs={8} sm={6}>
                  <Form.Item name="target_bler" label="目标 BLER">
                    <InputNumber min={0.01} max={0.20} step={0.01} style={{ width: '100%' }} disabled={techMode === 'WCDMA' || techMode === 'GSM'} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="stab_delay" label="稳定 (s)">
                    <InputNumber min={0.5} max={10} step={0.5} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="iterations" label="每场景次数">
                    <InputNumber min={1} max={1} disabled style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="subframes" label="子帧数">
                    <InputNumber min={50} max={1000} step={50} style={{ width: '100%' }} disabled={techMode === 'WCDMA' || techMode === 'GSM'} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_start" label="起始 (dBm)">
                    <InputNumber min={-100} max={-40} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_step" label="步进 (dB)">
                    <InputNumber min={0.5} max={5} step={0.5} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="power_stop" label="终止 (dBm)">
                    <InputNumber min={-130} max={-80} style={{ width: '100%' }} />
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
                  <Form.Item name="debounce_repeat_count" label="防抖">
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
                    不勾选则全程连续测试；勾选后，每完成 N 个信道的全部场景，进入下一信道前灭屏休息。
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
                            tooltip="完成该数量的信道（含全部场景）后，在开始下一信道前休息"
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
                          未启用：矩阵测试将不在信道之间插入休息。
                        </div>
                      </Col>
                    )
                  )}
                </Form.Item>
              </Row>
              <Row gutter={8} style={{ marginTop: 4 }}>
                <Col span={24}>
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>WCDMA 专用</div>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="wcdma_target_ber" label="目标 BER">
                    <InputNumber min={0.0001} max={0.01} step={0.0001} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="wcdma_ber_sample" label="BER 采样数">
                    <InputNumber min={1000} max={1000000} step={1000} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="wcdma_test_loop" label="Test Loop">
                    <Select
                      options={[
                        { value: 'MODE1', label: 'MODE1' },
                        { value: 'MODE2', label: 'MODE2' },
                      ]}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} sm={6}>
                  <div style={{ color: '#888', fontSize: 12, paddingTop: 28 }}>
                    B1 Mid：UL9750 / DL10700
                  </div>
                </Col>
              </Row>
              <Row gutter={8} style={{ marginTop: 4 }}>
                <Col span={24}>
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>GSM 专用</div>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="gsm_target_ber" label="目标 BER(比率，默认 2.4%)">
                    <InputNumber min={0.001} max={0.10} step={0.001} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={8} sm={6}>
                  <Form.Item name="gsm_ber_sample" label="FAST 采样数">
                    <InputNumber min={1000} max={228000} step={1000} style={{ width: '100%' }} />
                  </Form.Item>
                </Col>
                <Col xs={24} sm={12}>
                  <div style={{ color: '#888', fontSize: 12, paddingTop: 28 }}>
                    GSM850 CH128；G10 准备，G12 接听
                  </div>
                </Col>
              </Row>
              <div style={{ color: '#888', fontSize: 12, lineHeight: 1.5 }}>
                LTE：BLER/子帧；WCDMA/GSM：专用 BER。WCDMA 仅 3 信道。
              </div>
            </Card>
          </Col>
        </Row>

        <Row gutter={[8, 8]} style={{ marginTop: 8 }}>
          <Col xs={24}>
            <Card title="频段与信道" size="small">
              <Form.Item label="测试技术" style={{ marginBottom: 8 }}>
                <Radio.Group
                  value={techMode}
                  onChange={(e) => handleTechModeChange(e.target.value)}
                  optionType="button"
                  buttonStyle="solid"
                  size="small"
                >
                  <Radio.Button value="LTE">LTE</Radio.Button>
                  <Radio.Button value="WCDMA">WCDMA</Radio.Button>
                  <Radio.Button value="GSM">GSM</Radio.Button>
                  <Radio.Button value="NR">NR</Radio.Button>
                  <Radio.Button value="WIFI">WiFi</Radio.Button>
                </Radio.Group>
              </Form.Item>
              <div style={{ maxHeight: 160, overflow: 'auto', marginBottom: 8 }}>
                <Tabs
                  size="small"
                  activeKey={
                    techMode === 'LTE' ? 'lte'
                      : techMode === 'WCDMA' ? 'wcdma'
                        : techMode === 'GSM' ? 'gsm'
                          : techMode === 'NR' ? 'nr'
                            : 'wifi'
                  }
                  items={[
                    {
                      key: 'lte',
                      label: `LTE (${selectedLte.length})`,
                      disabled: techMode !== 'LTE',
                      children: (
                        <div>
                          <Space size={8} style={{ marginBottom: 6 }}>
                            <Button size="small" disabled={testRunning} onClick={() => setSelectedLte(lteBandIndex.map((item) => item.band))}>全选</Button>
                            <Button size="small" disabled={testRunning} onClick={() => setSelectedLte([])}>清空</Button>
                          </Space>
                          <Checkbox.Group
                            value={selectedLte}
                            onChange={(v) => setSelectedLte(v as string[])}
                            style={bandCheckboxGroupStyle}
                          >
                            {lteBandIndex.map((item) => (
                              <Checkbox key={item.band} value={item.band} style={{ marginInlineStart: 0 }}>
                                {renderBandCheckboxLabel(item.band, `${item.bandwidth_mhz}MHz`)}
                              </Checkbox>
                            ))}
                          </Checkbox.Group>
                        </div>
                      ),
                    },
                    {
                      key: 'wcdma',
                      label: `WCDMA (${selectedWcdma.length})`,
                      disabled: techMode !== 'WCDMA',
                      children: (
                        <div>
                          <Space size={8} style={{ marginBottom: 6 }}>
                            <Button size="small" disabled={testRunning} onClick={() => setSelectedWcdma(wcdmaBandIndex.map((item) => item.band))}>全选</Button>
                            <Button size="small" disabled={testRunning} onClick={() => setSelectedWcdma([])}>清空</Button>
                          </Space>
                          <Checkbox.Group
                            value={selectedWcdma}
                            onChange={(v) => setSelectedWcdma(v as string[])}
                            style={bandCheckboxGroupStyle}
                          >
                            {wcdmaBandIndex.map((item) => (
                              <Checkbox key={item.band} value={item.band} style={{ marginInlineStart: 0 }}>
                                {renderBandCheckboxLabel(item.band, `${item.bandwidth_mhz}MHz`)}
                              </Checkbox>
                            ))}
                          </Checkbox.Group>
                        </div>
                      ),
                    },
                    {
                      key: 'gsm',
                      label: `GSM (${selectedGsm.length}/${gsmBandIndex.length || 4})`,
                      disabled: techMode !== 'GSM',
                      children: (
                        <div>
                          <Space size={8} style={{ marginBottom: 8 }}>
                            <Button
                              size="small"
                              disabled={testRunning || techMode !== 'GSM' || !gsmBandIndex.length}
                              onClick={() => setSelectedGsm(gsmBandIndex.map((item) => item.band))}
                            >
                              全选四频
                            </Button>
                            <Button
                              size="small"
                              disabled={testRunning || techMode !== 'GSM' || selectedGsm.length === 0}
                              onClick={() => setSelectedGsm([])}
                            >
                              清空
                            </Button>
                            <span style={{ color: '#888', fontSize: 12 }}>
                              850/900/1800/1900 · 3 信道=L/M/H · 扫频步进 5/5/10/10
                            </span>
                          </Space>
                          <Checkbox.Group
                            value={selectedGsm}
                            onChange={(v) => setSelectedGsm(v as string[])}
                            style={bandCheckboxGroupStyle}
                          >
                            {gsmBandIndex.map((item) => {
                              const low = item.channels?.find((c) => String(c.position).toLowerCase() === 'low');
                              const mid = item.channels?.find((c) => String(c.position).toLowerCase() === 'mid');
                              const high = item.channels?.find((c) => String(c.position).toLowerCase() === 'high');
                              const lmh = [low, mid, high]
                                .filter(Boolean)
                                .map((c) => c!.ul_channel)
                                .join('/');
                              const hint = [
                                lmh ? `L/M/H ${lmh}` : null,
                                item.scan_step ? `扫步进${item.scan_step}` : null,
                                typeof item.channel_count_scan === 'number'
                                  ? `扫${item.channel_count_scan}点`
                                  : null,
                              ].filter(Boolean).join(' · ');
                              return (
                                <Checkbox key={item.band} value={item.band} style={{ marginInlineStart: 0 }}>
                                  {renderBandCheckboxLabel(item.band, hint || undefined)}
                                </Checkbox>
                              );
                            })}
                          </Checkbox.Group>
                        </div>
                      ),
                    },
                    {
                      key: 'nr',
                      label: `NR (${selectedNr.length})`,
                      disabled: techMode !== 'NR',
                      children: (
                        <Checkbox.Group
                          value={selectedNr}
                          onChange={(v) => setSelectedNr(v as string[])}
                          style={bandCheckboxGroupStyle}
                        >
                          {ALL_NR_BANDS.map((band) => (
                            <Checkbox key={band} value={band} style={{ marginInlineStart: 0 }}>
                              {renderBandCheckboxLabel(band)}
                            </Checkbox>
                          ))}
                        </Checkbox.Group>
                      ),
                    },
                    {
                      key: 'wifi',
                      label: 'WiFi',
                      disabled: techMode !== 'WIFI',
                      children: (
                        <div style={{ color: '#666', fontSize: 12 }}>
                          WiFi 频段细分后续扩展。
                        </div>
                      ),
                    },
                  ]}
                />
              </div>
              <Row gutter={8} align="middle">
                <Col flex="none">
                  <Space size="middle">
                    <Checkbox
                      checked={channelMode === 'scan'}
                      disabled={techMode === 'WCDMA' || techMode === 'NR' || techMode === 'WIFI'}
                      onChange={(e) => handleChannelModeToggle('scan', e.target.checked)}
                    >
                      扫频
                    </Checkbox>
                    <Checkbox
                      checked={channelMode === 'top3'}
                      disabled={techMode === 'NR' || techMode === 'WIFI'}
                      onChange={(e) => handleChannelModeToggle('top3', e.target.checked)}
                    >
                      3 信道
                    </Checkbox>
                  </Space>
                </Col>
                <Col flex="auto">
                  <span style={{ color: '#888', fontSize: 12 }}>
                    {techMode === 'WCDMA'
                      ? 'WCDMA 仅 3 信道（无扫频）· Band→L/M/H→场景；同信道复用 Loop Mode，换信道/换 Band 软重配'
                      : techMode === 'GSM'
                        ? 'GSM 四频：850/900/1800/1900；3 信道=L/M/H；扫频步进 850/900=5、1800/1900=10 · Band→信道→场景'
                        : '互斥必选 · 顺序 Band→信道→场景'}
                    {(techMode === 'LTE' || techMode === 'WCDMA' || techMode === 'GSM') && channelMode && (
                      <> · 预计信道 {estimateChannelCount(selectedBandsForTech, channelMode, activeBandIndex)}</>
                    )}
                  </span>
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
              <div style={{ color: '#666', fontSize: 12, marginBottom: 8 }}>
                灭屏为基准。
              </div>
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
            extra={<span style={{ color: '#666', fontSize: 12 }}>测试中显示最新探底点，完成后更新为最终值</span>}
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
