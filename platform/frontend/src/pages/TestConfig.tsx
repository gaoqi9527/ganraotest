import { useCallback, useEffect, useRef, useState } from 'react';
import { Card, Collapse, Descriptions, Form, Select, Button, message, Space, Tabs, Checkbox, Row, Col, InputNumber, Radio, Tooltip, Table, Tag, Steps } from 'antd';
import { ApiOutlined, DisconnectOutlined, DownloadOutlined, PlayCircleOutlined, ReloadOutlined, SaveOutlined } from '@ant-design/icons';
import api from '../api/client';

const ALL_LTE_BANDS = ['B1','B2','B3','B4','B5','B7','B8','B12','B13','B17','B20','B25','B26','B28','B66','B38','B40','B41'];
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
const DEFAULT_APK_SCENARIOS = ['screen_off', 'screen_on', 'rear_camera', 'vibrator', 'glyph_torch'];

type LiveLogRow = {
  key: string;
  systemTime: string;
  logType: 'search_log' | 'event_log';
  taskId?: number;
  scenario: string;
  band: string;
  dlChannel: string | number;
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

export default function TestConfig() {
  const [devices, setDevices] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [techMode, setTechMode] = useState<'LTE' | 'NR' | 'WIFI'>('LTE');
  const [selectedLte, setSelectedLte] = useState<string[]>(['B3']);
  const [selectedNr, setSelectedNr] = useState<string[]>(['N78']);
  const [starting, setStarting] = useState(false);
  const [scenarioDebugging, setScenarioDebugging] = useState(false);
  const [scenarioStopping, setScenarioStopping] = useState(false);
  const [apkInstalling, setApkInstalling] = useState(false);
  const [apkVerifying, setApkVerifying] = useState(false);
  const [scenarioRunId, setScenarioRunId] = useState<string>();
  const [scenarioRunStatus, setScenarioRunStatus] = useState<string>();
  const [liveLogRows, setLiveLogRows] = useState<LiveLogRow[]>([]);
  const [liveSensitivityRows, setLiveSensitivityRows] = useState<LiveSensitivityRow[]>([]);
  const [liveSensitivityScenarios, setLiveSensitivityScenarios] = useState<string[]>([]);
  const [labSteps, setLabSteps] = useState<LabStep[]>([]);
  const [labConnected, setLabConnected] = useState(false);
  const [labHost, setLabHost] = useState('');
  const [labRunning, setLabRunning] = useState(false);
  const [labCurrentStep, setLabCurrentStep] = useState(0);
  const [labLogs, setLabLogs] = useState<LabLogRow[]>([]);
  const [labPreview, setLabPreview] = useState<any>(null);
  const [labPreviewLoading, setLabPreviewLoading] = useState(false);
  const scenarioPollTimer = useRef<number>();
  const liveLogContainer = useRef<HTMLDivElement>(null);
  const [form] = Form.useForm();

  useEffect(() => {
    Promise.all([
      api.get('/devices/'),
      api.get('/instruments/'),
      api.get('/lab/steps'),
    ]).then(([d, i, stepRes]) => {
      setDevices(d.data);
      setInstruments(i.data);
      setLabSteps(stepRes.data || []);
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

  const labPayload = () => {
    const values = form.getFieldsValue(true);
    const band = techMode === 'LTE' ? selectedLte[0] : selectedNr[0];
    return {
      band: band || 'B3',
      instrument: {
        output_level_dbm: values.registration_power ?? -55,
        ext_loss: {
          ul_db: values.ul_loss_db ?? 25,
          dl_db: values.dl_loss_db ?? 25,
        },
      },
      timeout_s: 5,
      wait_registration_s: 45,
      measurements_per_step: values.subframes ?? 200,
      target_bler: values.target_bler ?? 0.05,
      debounce_repeat_count: 3,
      sweep_start_dbm: values.power_start ?? -80,
      sweep_step_db: values.power_step ?? 1,
      sweep_stop_dbm: values.power_stop ?? -110,
      phone_serial: values.phone_serial || '',
    };
  };

  const loadLabPreview = async () => {
    const values = form.getFieldsValue(true);
    const band = techMode === 'LTE' ? selectedLte[0] : selectedNr[0];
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
      setLabConnected(Boolean(response.data.connected));
      setLabHost(response.data.host ? `${response.data.host}:${response.data.port}` : '');
    } catch {
      setLabConnected(false);
      setLabHost('');
    }
  // The form instance and selected values are intentionally read only on user action.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instruments]);

  const runLabStep = async (step: LabStep, index: number) => {
    const instrumentId = selectedInstrumentId();
    setLabRunning(true);
    setLabCurrentStep(index);
    try {
      if (step.id === 'preview') {
        message.info('预览配置请在“仪表状态”页面查看');
        return;
      }
      const response = await api.post(`/lab/${instrumentId}/steps/${step.id}`, labPayload());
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
      if (step.id === 'connect') {
        setLabConnected(true);
        setLabHost(response.data.host ? `${response.data.host}:${response.data.port}` : '');
      }
      if (response.data.ok === false) {
        message.error(`${step.title} 有命令失败，请查看下方 SCPI 日志`);
      } else {
        message.success(response.data.message || `${step.title} 完成`);
      }
      await refreshLabStatus(instrumentId);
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
      phone_state: control === 'adb' ? { screen } : { emc_module: id, screen },
    }));

  const handleStart = async () => {
    setStarting(true);
    try {
      const values = await form.validateFields();
      const bands = techMode === 'LTE' ? selectedLte : selectedNr;
      if (techMode === 'WIFI' || bands.length !== 1) {
        message.error('单信道场景探底仅支持选择一个 LTE 或 NR 频段');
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

      const res = await api.post(`/lab/${values.callbox_name}/scenario-channel-batch`, {
        band: bands[0],
        phone_serial: values.phone_serial,
        instrument: {
          output_level_dbm: values.registration_power,
          ext_loss: {
            ul_db: values.ul_loss_db,
            dl_db: values.dl_loss_db,
          },
        },
        dl_channel: values.dl_channel,
        ul_channel: values.ul_channel,
        target_bler: values.target_bler,
        sweep_start_dbm: values.power_start,
        sweep_stop_dbm: values.power_stop,
        sweep_step_db: values.power_step,
        measurements_per_step: values.subframes,
        debounce_repeat_count: 3,
        wait_registration_s: 60,
        iterations: values.iterations,
        stabilisation_delay_s: values.stab_delay,
        recovery_profile: values.recovery_profile,
        scenarios,
      });
      setScenarioRunId(res.data.test_run_id);
      setScenarioRunStatus('running');
      setLiveLogRows([]);
      setLiveSensitivityRows([]);
      setLiveSensitivityScenarios([]);
      message.success(`单信道场景批次已启动：${res.data.test_run_id.slice(0, 8)}`);
      pollScenarioRun(res.data.test_run_id);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '启动测试失败');
    } finally {
      setStarting(false);
    }
  };

  const pollScenarioRun = (runId: string) => {
    if (scenarioPollTimer.current !== undefined) {
      window.clearInterval(scenarioPollTimer.current);
    }

    const refresh = async () => {
      try {
        const [statusRes, eventsRes, resultsRes] = await Promise.all([
          api.get(`/lab/runs/${runId}/status`),
          api.get(`/lab/runs/${runId}/events`),
          api.get(`/results/run/${runId}`),
        ]);
        const status = String(statusRes.data.status || '');
        const tasks = statusRes.data.tasks || [];
        const taskById = new Map<number, any>(tasks.map((task: any) => [task.id, task]));
        const resultById = new Map<number, any>(
          (resultsRes.data || []).map((result: any) => [result.id, result]),
        );
        const pointResponses = await Promise.all(tasks.map(async (task: any) => {
          const response = await api.get(`/lab/tasks/${task.id}/search-log`);
          return { task, points: response.data.points || [] };
        }));

        const rows: LiveLogRow[] = [];
        pointResponses.forEach(({ task, points }) => {
          points.forEach((point: any) => {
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
        (eventsRes.data.events || []).forEach((event: any) => {
          const task = taskById.get(event.task_record_id);
          rows.push({
            key: `event-${event.id}`,
            systemTime: event.created_at || '',
            logType: 'event_log',
            taskId: event.task_record_id || undefined,
            scenario: task?.scenario || '',
            band: task?.band || '',
            dlChannel: task?.dl_channel ?? '',
            eventCategory: event.category || '',
            eventLevel: event.level || '',
            message: event.message || '',
            details: event.payload ? JSON.stringify(event.payload) : '',
          });
        });

        rows.sort((a, b) => a.systemTime.localeCompare(b.systemTime) || a.key.localeCompare(b.key));
        setLiveLogRows(rows);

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
          const latestPoint = points[points.length - 1];
          const power = finalResult?.sensitivity_dbm ?? latestPoint?.power_dbm;
          if (power !== undefined && power !== null) {
            summary[task.scenario] = power;
          }
          summaryByChannel.set(key, summary);
        });
        const summaryRows = Array.from(summaryByChannel.values());
        summaryRows.forEach((summary) => {
          const screenOffPower = summary.screen_off;
          scenarios.forEach((scenario) => {
            const power = summary[scenario];
            if (
              scenario !== 'screen_off'
              && typeof power === 'number'
              && typeof screenOffPower === 'number'
            ) {
              summary[`${scenario}_difference`] = Number((power - screenOffPower).toFixed(2));
            }
          });
        });
        setLiveSensitivityScenarios(scenarios);
        setLiveSensitivityRows(summaryRows);
        setScenarioRunStatus(status);
        if (status !== 'running') {
          if (scenarioPollTimer.current !== undefined) {
            window.clearInterval(scenarioPollTimer.current);
            scenarioPollTimer.current = undefined;
          }
          if (status === 'completed') {
            message.success('单信道场景批次已完成，可导出完整灵敏度 Excel');
          } else {
            message.warning(`批次结束，状态：${status}`);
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

  const exportScenarioRun = () => {
    if (!scenarioRunId) {
      message.warning('请先启动单信道场景批次');
      return;
    }
    window.open(`/api/export/run/${scenarioRunId}/sensitivity.xlsx`, '_blank');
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
    <div>
      <h1>测试配置</h1>
      <Form form={form} layout="vertical" initialValues={{
        callbox_name: instruments[0]?.name,
        phone_serial: devices[0]?.serial,
        target_bler: 0.05, stab_delay: 3, iterations: 1,
        recovery_profile: 'default',
        power_start: -80, power_stop: -110, power_step: 1, subframes: 200,
        registration_power: -55, ul_loss_db: 25, dl_loss_db: 25,
        dl_channel: 1575, ul_channel: 19575,
        ...Object.fromEntries(DEFAULT_APK_SCENARIOS.map((id) => [`include_${id}`, true])),
      }}>
        <Card
          title="仪表连接与分步调试"
          size="small"
          style={{ marginBottom: 16 }}
          extra={
            <Space>
              <Tag color={labConnected ? 'green' : 'default'}>
                {labConnected ? `已连接 ${labHost}` : '未连接'}
              </Tag>
              <Button icon={<ReloadOutlined />} onClick={() => refreshLabStatus()}>
                刷新状态
              </Button>
              {labConnected ? (
                <>
                  <Button icon={<DisconnectOutlined />} onClick={disconnectLabInstrument}>
                    断开
                  </Button>
                  <Button
                    icon={<ApiOutlined />}
                    onClick={() => {
                      const connectStep = labSteps.find((step) => step.id === 'connect');
                      if (connectStep) void runLabStep(connectStep, 0);
                    }}
                    loading={labRunning}
                  >
                    断开并重连
                  </Button>
                </>
              ) : (
                <Button
                  type="primary"
                  icon={<ApiOutlined />}
                  onClick={() => {
                    const connectStep = labSteps.find((step) => step.id === 'connect');
                    if (connectStep) void runLabStep(connectStep, 0);
                  }}
                  loading={labRunning}
                >
                  连接仪表
                </Button>
              )}
            </Space>
          }
        >
          <Collapse
            items={[{
              key: 'step-debug',
              label: '展开分步调试（S0–S14）',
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
                  <Space wrap style={{ marginTop: 12 }}>
                    {labSteps.map((step, index) => (
                      <Button
                        key={step.id}
                        icon={<PlayCircleOutlined />}
                        loading={labRunning}
                        onClick={() => void runLabStep(step, index)}
                      >
                        {step.title}
                      </Button>
                    ))}
                  </Space>
                  <Table<LabLogRow>
                    style={{ marginTop: 12 }}
                    size="small"
                    pagination={{ pageSize: 6 }}
                    dataSource={labLogs}
                    locale={{ emptyText: '点击步骤模块后，在此显示 SCPI 命令与响应' }}
                    columns={[
                      { title: '时间', dataIndex: 'time', width: 90 },
                      { title: '步骤', dataIndex: 'stepTitle', width: 130 },
                      { title: 'SCPI', dataIndex: 'command', width: 220 },
                      {
                        title: '响应',
                        dataIndex: 'response',
                        render: (value: string, row: LabLogRow) => (
                          <Space>
                            <span style={{ color: row.ok ? undefined : '#cf1322' }}>{value}</span>
                            {row.registered === true && <Tag color="green">驻网</Tag>}
                            {row.registered === false && <Tag color="red">未驻网</Tag>}
                          </Space>
                        ),
                      },
                      {
                        title: '结果',
                        dataIndex: 'ok',
                        width: 70,
                        render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
                      },
                    ]}
                  />
                </>
              ),
            }]}
          />
        </Card>

        <Card title="基本信息" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="callbox_name" label="仪表" rules={[{ required: true, message: '请选择仪表' }]}>
                <Select
                  onChange={(instrumentId) => void refreshLabStatus(instrumentId)}
                  options={instruments
                    .filter((i: any) => {
                      const name = String(i.name || '').toLowerCase();
                      if (techMode === 'LTE') return name.includes('mt8821') || !name.includes('wifi');
                      if (techMode === 'NR') return name.includes('mt8000') || !name.includes('wifi');
                      return name.includes('cmw500') || name.includes('wifi');
                    })
                    .map((i: any) => ({ value: i.name, label: i.name }))}
                  placeholder="选择仪表"
                />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="phone_serial" label="手机序列号" rules={[{ required: true, message: '请选择手机' }]}>
                <Select
                  options={devices.map((d: any) => ({ value: d.serial, label: `${d.serial} (${d.model || '未知型号'})` }))}
                  placeholder="选择被测手机"
                  notFoundContent="未检测到 ADB 设备，请连接手机"
                />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="registration_power" label="OLVL 注网功率 (dBm)">
                <InputNumber min={-100} max={0} step={1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="ul_loss_db" label="UL 线损 (dB)">
                <InputNumber min={0} max={100} step={0.1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="dl_loss_db" label="DL 线损 (dB)">
                <InputNumber min={0} max={100} step={0.1} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Card
            type="inner"
            title="将下发的配置"
            size="small"
            extra={
              <Button size="small" onClick={() => void loadLabPreview()} loading={labPreviewLoading}>
                刷新配置预览
              </Button>
            }
          >
            {labPreview?.setup ? (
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
              <span style={{ color: '#888' }}>点击“刷新配置预览”查看仪表将下发的 SIM、信道、带宽、OLVL 与线损。</span>
            )}
          </Card>
        </Card>

        <Card title="APK 安装与校验" size="small" style={{ marginBottom: 16 }}>
          <Space>
            <Button onClick={handleApkInstall} loading={apkInstalling}>
              安装 EMC_Test.apk
            </Button>
            <Button onClick={handleApkVerify} loading={apkVerifying}>
              APK 校验（授权 Glyph）
            </Button>
          </Space>
        </Card>

        <Card title="选择频段" size="small" style={{ marginBottom: 16 }}>
          <Form.Item label="测试技术" style={{ marginBottom: 12 }}>
            <Radio.Group
              value={techMode}
              onChange={(e) => setTechMode(e.target.value)}
              optionType="button"
              buttonStyle="solid"
            >
              <Radio.Button value="LTE">LTE（MT8821）</Radio.Button>
              <Radio.Button value="NR">NR（MT8000）</Radio.Button>
              <Radio.Button value="WIFI">WiFi（CMW500）</Radio.Button>
            </Radio.Group>
          </Form.Item>
          <Tabs items={[
            {
              key: 'lte', label: `LTE 频段 (已选 ${selectedLte.length} 个)`,
              disabled: techMode !== 'LTE',
              children: (
                <Checkbox.Group
                  options={ALL_LTE_BANDS.map(b => ({ label: b, value: b }))}
                  value={selectedLte}
                  onChange={(v) => setSelectedLte(v as string[])}
                />
              ),
            },
            {
              key: 'nr', label: `NR 频段 (已选 ${selectedNr.length} 个)`,
              disabled: techMode !== 'NR',
              children: (
                <Checkbox.Group
                  options={ALL_NR_BANDS.map(b => ({ label: b, value: b }))}
                  value={selectedNr}
                  onChange={(v) => setSelectedNr(v as string[])}
                />
              ),
            },
            {
              key: 'wifi', label: 'WiFi 场景',
              disabled: techMode !== 'WIFI',
              children: (
                <div style={{ color: '#666' }}>
                  当前 WiFi 频段细分先用固定集合（2.4G/5G），后续可扩展为信道级配置。
                </div>
              ),
            },
          ]} />
        </Card>

        <Card title="单信道设置" size="small" style={{ marginBottom: 16 }}>
          <div style={{ color: '#666', marginBottom: 12 }}>
            开始测试将只在此 DL/UL Channel 下，依次执行所选场景并保存完整探底 Log。
          </div>
          <Row gutter={16}>
            <Col span={6}>
              <Form.Item name="dl_channel" label="DL Channel" rules={[{ required: true, message: '请输入 DL Channel' }]}>
                <InputNumber min={0} precision={0} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="ul_channel" label="UL Channel" rules={[{ required: true, message: '请输入 UL Channel' }]}>
                <InputNumber min={0} precision={0} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
        </Card>

        <Card title="测试场景" size="small" style={{ marginBottom: 16 }}>
          <div style={{ color: '#666', marginBottom: 12 }}>
            除 screen_off / screen_on 由平台 ADB 控制外，其余场景 ID 与 EMC Test Tool APK 的 TestModule ID 完全一致；开始测试会按勾选顺序逐个执行，每个场景仅测一次。
          </div>
          <Row gutter={16}>
            {APK_SCENARIOS.map(({ id, label }) => (
              <Col span={8} key={id}>
                <Form.Item name={`include_${id}`} valuePropName="checked">
                  <Checkbox>{id}（{label}）</Checkbox>
                </Form.Item>
              </Col>
            ))}
          </Row>
          <Space>
            <Button
              icon={<PlayCircleOutlined />}
              onClick={handleScenarioDebug}
              loading={scenarioDebugging}
            >
              场景调试
            </Button>
            <Button
              danger
              onClick={handleScenarioStop}
              loading={scenarioStopping}
            >
              停止场景
            </Button>
          </Space>
        </Card>

        <Card title="灵敏度测试参数" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={4}><Form.Item name="target_bler" label="目标 BLER"><InputNumber min={0.01} max={0.20} step={0.01} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="stab_delay" label="稳定时间 (秒)"><InputNumber min={0.5} max={10} step={0.5} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}>
              <Form.Item name="iterations" label="每场景次数">
                <InputNumber min={1} max={1} disabled style={{ width: '100%' }} />
              </Form.Item>
              <span style={{ color: '#888', fontSize: 12 }}>单信道批次固定只测一次</span>
            </Col>
            <Col span={4}><Form.Item name="power_start" label="起始功率 (dBm)"><InputNumber min={-90} max={-40} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="power_stop" label="终止功率 (dBm)"><InputNumber min={-130} max={-80} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="power_step" label="步长 (dB)"><InputNumber min={0.5} max={5} step={0.5} style={{ width: '100%' }} /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={4}><Form.Item name="subframes" label="每步子帧数"><InputNumber min={50} max={1000} step={50} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={6}>
              <Form.Item name="recovery_profile" label="恢复策略">
                <Select
                  options={[
                    { value: 'default', label: 'default（平衡）' },
                    { value: 'conservative', label: 'conservative（保守）' },
                    { value: 'aggressive', label: 'aggressive（激进）' },
                  ]}
                />
              </Form.Item>
              <Tooltip
                title={
                  'default：平衡重试；conservative：动作轻、等待长，适合稳定验证；aggressive：动作重、恢复快，适合夜间无人值守压测。'
                }
              >
                <span style={{ color: '#888', fontSize: 12 }}>策略说明</span>
              </Tooltip>
            </Col>
          </Row>
        </Card>

        <Space>
          <Button type="primary" size="large" icon={<PlayCircleOutlined />} onClick={handleStart} loading={starting}>
            开始测试
          </Button>
          <Button
            size="large"
            icon={<DownloadOutlined />}
            onClick={exportScenarioRun}
            disabled={!scenarioRunId}
          >
            导出完整灵敏度 Excel
          </Button>
          <Button size="large" icon={<SaveOutlined />}>保存计划</Button>
          {scenarioRunId && (
            <span style={{ color: '#666' }}>
              批次 {scenarioRunId.slice(0, 8)} · {scenarioRunStatus || 'running'}
            </span>
          )}
        </Space>

        {scenarioRunId && (
          <Card
            title="实时最终灵敏度汇总"
            size="small"
            style={{ marginTop: 16 }}
            extra={<span style={{ color: '#666' }}>测试中显示当前最新探底点，完成后自动更新为最终灵敏度</span>}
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
                  if (scenario === 'screen_off') {
                    return [scenarioColumn];
                  }
                  return [
                    scenarioColumn,
                    {
                      title: `${scenario} 相对灭屏差值(dB)`,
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
            style={{ marginTop: 16 }}
            extra={<span style={{ color: '#666' }}>已显示 {liveLogRows.length} 条</span>}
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
                    render: (value: string) => value ? value.replace('T', ' ').replace(/\.\d+/, '') : '-',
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
