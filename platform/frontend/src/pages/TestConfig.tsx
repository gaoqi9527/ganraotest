import { useEffect, useRef, useState } from 'react';
import { Card, Form, Input, Select, Button, message, Space, Tabs, Checkbox, Row, Col, InputNumber, Radio, Tooltip, Table, Tag } from 'antd';
import { DownloadOutlined, PlayCircleOutlined, SaveOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { dump as yamlDump } from 'js-yaml';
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

function toYaml(obj: Record<string, unknown>): string {
  return yamlDump(obj, { indent: 2, lineWidth: -1, noRefs: true });
}

export default function TestConfig() {
  const navigate = useNavigate();
  const [projects, setProjects] = useState<any[]>([]);
  const [devices, setDevices] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [plans, setPlans] = useState<any[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState<string>();
  const [techMode, setTechMode] = useState<'LTE' | 'NR' | 'WIFI'>('LTE');
  const [selectedLte, setSelectedLte] = useState<string[]>(['B3']);
  const [selectedNr, setSelectedNr] = useState<string[]>(['N78']);
  const [starting, setStarting] = useState(false);
  const [quickStarting, setQuickStarting] = useState(false);
  const [scenarioDebugging, setScenarioDebugging] = useState(false);
  const [scenarioStopping, setScenarioStopping] = useState(false);
  const [apkInstalling, setApkInstalling] = useState(false);
  const [apkVerifying, setApkVerifying] = useState(false);
  const [scenarioRunId, setScenarioRunId] = useState<string>();
  const [scenarioRunStatus, setScenarioRunStatus] = useState<string>();
  const [liveLogRows, setLiveLogRows] = useState<LiveLogRow[]>([]);
  const [liveSensitivityRows, setLiveSensitivityRows] = useState<LiveSensitivityRow[]>([]);
  const [liveSensitivityScenarios, setLiveSensitivityScenarios] = useState<string[]>([]);
  const scenarioPollTimer = useRef<number>();
  const liveLogContainer = useRef<HTMLDivElement>(null);
  const [form] = Form.useForm();

  useEffect(() => {
    Promise.all([
      api.get('/projects/'),
      api.get('/devices/'),
      api.get('/instruments/'),
      api.get('/test-plans/'),
    ]).then(([p, d, i, t]) => {
      setProjects(p.data);
      setDevices(d.data);
      setInstruments(i.data);
      setPlans(t.data || []);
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

  const selectedScenarios = (values: any) => APK_SCENARIOS
    .filter(({ id }) => values[`include_${id}`])
    .map(({ id, label, screen, control }) => ({
      name: id,
      display_name: `${id}（${label}）`,
      reference: id === 'screen_off',
      phone_state: control === 'adb' ? { screen } : { emc_module: id, screen },
    }));

  const buildYaml = (values: any) => {
    const techs = [];
    if (techMode === 'LTE' && selectedLte.length) techs.push({ name: 'LTE', bands: selectedLte });
    if (techMode === 'NR' && selectedNr.length) techs.push({ name: 'NR', bands: selectedNr });
    if (techMode === 'WIFI') techs.push({ name: 'WIFI', bands: ['WIFI_2G', 'WIFI_5G'] });
    const scenarios = selectedScenarios(values);
    return {
      name: values.plan_name || '自定义测试计划',
      description: values.plan_description || '',
      settings: {
        target_bler: values.target_bler || 0.05,
        stabilisation_delay_s: values.stab_delay || 3.0,
        iterations: values.iterations || 3,
        recovery_profile: values.recovery_profile || 'default',
        power_sweep: {
          start_dbm: values.power_start || -80,
          stop_dbm: values.power_stop || -110,
          step_db: values.power_step || 1,
          measurements_per_step: values.subframes || 200,
        },
      },
      technologies: techs,
      scenarios,
    };
  };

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

  const handleQuickStart = async () => {
    if (!selectedPlanId) {
      message.error('请先选择已有计划');
      return;
    }
    setQuickStarting(true);
    try {
      const values = form.getFieldsValue();
      if (!values.project_id) {
        message.error('请选择项目');
        setQuickStarting(false);
        return;
      }
      if (!values.callbox_name) {
        message.error('请选择仪表');
        setQuickStarting(false);
        return;
      }
      if (!values.phone_serial) {
        message.error('请选择手机');
        setQuickStarting(false);
        return;
      }

      const runRes = await api.post('/test-runs/', {
        project_id: values.project_id,
        test_plan_id: selectedPlanId,
        phone_serial: values.phone_serial,
        phone_model: values.phone_model || '',
        callbox_name: values.callbox_name,
        notes: values.notes || '',
      });

      await api.post(`/test-runs/${runRes.data.id}/start`);
      navigate(`/monitor/${runRes.data.id}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '启动已有计划失败');
      setQuickStarting(false);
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
        plan_name: '全频段 Desense 扫描',
        project_id: projects[0]?.id,
        callbox_name: instruments[0]?.name,
        phone_serial: devices[0]?.serial,
        target_bler: 0.05, stab_delay: 3, iterations: 1,
        recovery_profile: 'default',
        power_start: -80, power_stop: -110, power_step: 1, subframes: 200,
        dl_channel: 1575, ul_channel: 19575,
        ...Object.fromEntries(DEFAULT_APK_SCENARIOS.map((id) => [`include_${id}`, true])),
      }}>
        <Card title="已有计划快速运行" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={16}>
              <Select
                style={{ width: '100%' }}
                placeholder="选择一个已有计划（推荐）"
                value={selectedPlanId}
                onChange={(v) => setSelectedPlanId(v)}
                options={plans.map((p: any) => ({ value: p.id, label: p.name }))}
              />
            </Col>
            <Col span={8}>
              <Button
                type="primary"
                block
                icon={<PlayCircleOutlined />}
                onClick={handleQuickStart}
                loading={quickStarting}
              >
                运行选中计划
              </Button>
            </Col>
          </Row>
        </Card>

        <Card title="基本信息" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="plan_name" label="计划名称" rules={[{ required: true, message: '请输入计划名称' }]}>
                <Input />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="project_id" label="项目" rules={[{ required: true, message: '请选择项目' }]}>
                <Select options={projects.map((p: any) => ({ value: p.id, label: `${p.code} - ${p.name}` }))} placeholder="选择项目" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="callbox_name" label="仪表" rules={[{ required: true, message: '请选择仪表' }]}>
                <Select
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
            <Col span={8}>
              <Form.Item name="phone_serial" label="手机序列号" rules={[{ required: true, message: '请选择手机' }]}>
                <Select
                  options={devices.map((d: any) => ({ value: d.serial, label: `${d.serial} (${d.model || '未知型号'})` }))}
                  placeholder="选择被测手机"
                  notFoundContent="未检测到 ADB 设备，请连接手机"
                />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="phone_model" label="手机型号">
                <Input placeholder="如 SM-G9910" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="notes" label="备注">
                <Input placeholder="选填" />
              </Form.Item>
            </Col>
          </Row>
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
