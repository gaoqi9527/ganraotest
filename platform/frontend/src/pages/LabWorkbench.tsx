import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Steps,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ApiOutlined,
  DisconnectOutlined,
  DotChartOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import axios from 'axios';
import api from '../api/client';

const apiLong = axios.create({ baseURL: '/api', timeout: 900000 });

const { Text, Paragraph } = Typography;

interface StepMeta {
  id: string;
  title: string;
  description: string;
  scpi?: boolean;
}

interface ScpiResult {
  command: string;
  response: string;
  ok: boolean;
  parsed_code?: number | null;
  parsed_bler?: number | null;
  registered?: boolean | null;
}

interface LogRow extends ScpiResult {
  key: string;
  step_id: string;
  step_title: string;
  time: string;
}

const defaultInstrument = {
  // 注网用较强电平；扫灵敏度时用右侧 sweep 单独降功率
  output_level_dbm: -55,
  ext_loss: { ul_db: 25, dl_db: 25 },
};

export default function LabWorkbench() {
  const navigate = useNavigate();
  const [instruments, setInstruments] = useState<any[]>([]);
  const [steps, setSteps] = useState<StepMeta[]>([]);
  const [instrumentId, setInstrumentId] = useState('mt8821_lte');
  const [band, setBand] = useState('B3');
  const [connected, setConnected] = useState(false);
  const [host, setHost] = useState('');
  const [preview, setPreview] = useState<any>(null);
  const [currentStep, setCurrentStep] = useState(0);
  const [running, setRunning] = useState(false);
  const [logs, setLogs] = useState<LogRow[]>([]);
  const [lastSessionId, setLastSessionId] = useState<string | null>(null);
  const [instCfg, setInstCfg] = useState(defaultInstrument);
  const [customCmd, setCustomCmd] = useState('TPUT_BLER?');
  const [sweepCfg, setSweepCfg] = useState({
    start_dbm: -85,
    step_db: 2,
    target_bler: 0.05,
    measurements_per_step: 100,
    debounce_repeat_count: 3,
  });
  const [scanCfg, setScanCfg] = useState({
    start_ul: 19200,
    end_ul: 19949,
    step: 50,
  });
  const [phase3Cfg, setPhase3Cfg] = useState({ runs: 10, max_spread_db: 2.0 });
  const [phase3Running, setPhase3Running] = useState(false);
  const [phase3Progress, setPhase3Progress] = useState<string>('');
  const [resumableRuns, setResumableRuns] = useState<
    Array<{
      test_run_id: string;
      status: string;
      instrument_id: string;
      incomplete_count: number;
      notes?: string;
    }>
  >([]);
  const [resumeLoading, setResumeLoading] = useState<string | null>(null);
  const [phoneSerial, setPhoneSerial] = useState('00360365F000034');
  const [e2eRunning, setE2eRunning] = useState(false);
  const [e2eResult, setE2eResult] = useState<{
    sensitivity?: number;
    bler?: number;
    test_run_id?: string;
    task_record_id?: number;
  } | null>(null);

  const appendLogs = useCallback(
    (stepId: string, stepTitle: string, results: ScpiResult[]) => {
      const now = new Date().toLocaleTimeString();
      setLogs((prev) => [
        ...results.map((r, i) => ({
          ...r,
          key: `${Date.now()}-${stepId}-${i}`,
          step_id: stepId,
          step_title: stepTitle,
          time: now,
        })),
        ...prev,
      ]);
    },
    [],
  );

  const refreshStatus = useCallback(async (id = instrumentId) => {
    try {
      const res = await api.get(`/lab/${id}/status`);
      setConnected(res.data.connected);
      setHost(res.data.host ? `${res.data.host}:${res.data.port}` : '');
    } catch {
      setConnected(false);
    }
  }, [instrumentId]);

  const loadResumableRuns = useCallback(async () => {
    try {
      const res = await api.get('/lab/runs/resumable', { params: { limit: 10 } });
      setResumableRuns(res.data || []);
    } catch {
      setResumableRuns([]);
    }
  }, []);

  const resumeLabRun = async (testRunId: string) => {
    setResumeLoading(testRunId);
    try {
      const ok = await ensureInstrumentConnected();
      if (!ok) return;
      const res = await api.post(`/lab/runs/${testRunId}/resume`, {
        include_failed: true,
        include_partial: true,
        clear_points: false,
      });
      message.success(`续测已启动：${res.data.incomplete_count} 个任务（保留已落库测点）`);
      loadResumableRuns();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '续测启动失败');
    } finally {
      setResumeLoading(null);
    }
  };

  const loadPreview = useCallback(async () => {
    const res = await api.get(`/lab/${instrumentId}/preview`, {
      params: { band, output_level_dbm: instCfg.output_level_dbm },
    });
    setPreview(res.data);
  }, [instrumentId, band, instCfg.output_level_dbm]);

  useEffect(() => {
    Promise.all([api.get('/instruments/'), api.get('/lab/steps')])
      .then(([instRes, stepRes]) => {
        setInstruments(instRes.data);
        setSteps(stepRes.data);
      })
      .catch(() => message.error('加载实验室配置失败'));
    refreshStatus();
    loadResumableRuns();
  }, [refreshStatus, loadResumableRuns]);

  useEffect(() => {
    loadPreview().catch(() => undefined);
  }, [loadPreview]);

  const payload = () => ({
    band,
    instrument: instCfg,
    timeout_s: 5,
    wait_registration_s: 45,
    measurements_per_step: sweepCfg.measurements_per_step,
    target_bler: sweepCfg.target_bler,
    debounce_repeat_count: sweepCfg.debounce_repeat_count,
    sweep_start_dbm: sweepCfg.start_dbm,
    sweep_step_db: sweepCfg.step_db,
    // 下限固定仪表约 -120；跨越 5% 提前停止，前端不再暴露 stop
    sweep_stop_dbm: -120,
    channel_scan_start_ul: scanCfg.start_ul,
    channel_scan_end_ul: scanCfg.end_ul,
    channel_scan_step: scanCfg.step,
    phone_serial: phoneSerial,
  });

  const ensureInstrumentConnected = async (): Promise<boolean> => {
    try {
      const res = await api.get(`/lab/${instrumentId}/status`);
      if (res.data.connected) {
        setConnected(true);
        setHost(res.data.host ? `${res.data.host}:${res.data.port}` : '');
        return true;
      }
      message.loading({ content: '正在自动连接仪表…', key: 'lab-connect', duration: 0 });
      const conn = await api.post(`/lab/${instrumentId}/steps/connect`, payload());
      setConnected(true);
      setHost(conn.data.host ? `${conn.data.host}:${conn.data.port}` : '');
      message.success({ content: '仪表已连接', key: 'lab-connect' });
      return true;
    } catch (e: any) {
      message.error({
        content: e?.response?.data?.detail || '连接仪表失败，请检查网线/IP',
        key: 'lab-connect',
      });
      setConnected(false);
      return false;
    }
  };

  const pollPhase3Session = (sessionId: string) => {
    const timer = window.setInterval(async () => {
      try {
        const res = await api.get(`/lab/sessions/${sessionId}`);
        const data = res.data;
        setPhase3Progress(data.summary || '');
        if (data.status !== 'running') {
          window.clearInterval(timer);
          setPhase3Running(false);
          if (data.passed) {
            message.success(data.summary);
          } else {
            message.error(data.summary);
          }
          navigate(`/lab/sensitivity?id=${sessionId}`);
        }
      } catch {
        window.clearInterval(timer);
        setPhase3Running(false);
      }
    }, 4000);
  };

  const runChannelE2e = async () => {
    if (!phoneSerial.trim()) {
      message.warning('请填写手机 serial（adb devices）');
      return;
    }
    if (e2eRunning || phase3Running) return;
    setE2eRunning(true);
    setE2eResult(null);
    try {
      const ok = await ensureInstrumentConnected();
      if (!ok) return;
      const res = await apiLong.post(`/lab/${instrumentId}/channel-sensitivity`, payload());
      setE2eResult({
        sensitivity: res.data.sensitivity,
        bler: res.data.bler,
        test_run_id: res.data.test_run_id,
        task_record_id: res.data.task_record_id,
      });
      setLastSessionId(res.data.session_id);
      loadResumableRuns();
      message.success(res.data.summary);
      message.info({
        content: (
          <span>
            结果 {JSON.stringify({ sensitivity: res.data.sensitivity, bler: res.data.bler })} ·{' '}
            <a onClick={() => navigate(`/lab/sensitivity?id=${res.data.session_id}`)}>查看曲线</a>
          </span>
        ),
        duration: 10,
      });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '单信道 E2E 失败');
    } finally {
      setE2eRunning(false);
    }
  };

  const runPhase3Acceptance = async () => {
    if (!phoneSerial.trim()) {
      message.warning('请填写手机 serial');
      return;
    }
    if (e2eRunning || phase3Running) return;
    setPhase3Running(true);
    setPhase3Progress('启动中…');
    try {
      const ok = await ensureInstrumentConnected();
      if (!ok) {
        setPhase3Running(false);
        return;
      }
      const res = await api.post(`/lab/${instrumentId}/phase3-acceptance`, {
        ...payload(),
        runs: phase3Cfg.runs,
        max_spread_db: phase3Cfg.max_spread_db,
      });
      setLastSessionId(res.data.session_id);
      message.info(`后台运行中，共 ${phase3Cfg.runs} 轮，可在灵敏度判读页查看进度`);
      pollPhase3Session(res.data.session_id);
      loadResumableRuns();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || 'Phase3 启动失败');
      setPhase3Running(false);
    }
  };

  const runStep = async (step: StepMeta, index: number) => {
    setRunning(true);
    setCurrentStep(index);
    try {
      if (step.id === 'preview') {
        await loadPreview();
        message.success('配置预览已更新');
        return;
      }
      const res = await api.post(`/lab/${instrumentId}/steps/${step.id}`, payload());
      if (res.data.results?.length) {
        appendLogs(step.id, res.data.title || step.title, res.data.results);
      }
      if (step.id === 'connect') {
        setConnected(true);
        setHost(res.data.host ? `${res.data.host}:${res.data.port}` : '');
        message.success(res.data.message || '已断开并重连仪表');
        if (res.data.idn) {
          message.info(`探活: ${res.data.idn}`);
        }
      } else if (res.data.ok === false) {
        message.error(`${step.title} 有命令失败，请查看日志`);
      } else {
        message.success(`${step.title} 完成`);
      }
      if (res.data.summary) {
        message.info(res.data.summary);
      }
      if (res.data.parsed_bler != null) {
        message.success(`BLER = ${(res.data.parsed_bler * 100).toFixed(2)}%`);
      }
      if (res.data.sensitivity_dbm != null) {
        const rsrp = res.data.sensitivity_rsrp_report;
        message.success(
          rsrp != null
            ? `灵敏度 PASS ≈ ${res.data.sensitivity_dbm} dBm，RSRP 报告值≈ ${Number(rsrp).toFixed(1)}`
            : `灵敏度 ≈ ${res.data.sensitivity_dbm} dBm`,
        );
      }
      if (res.data.session_id) {
        setLastSessionId(res.data.session_id);
        if (step.id === 'bler_sweep' || step.id === 'read_bler' || step.id === 'band_scan') {
          message.info({
            content: (
              <span>
                结果已落盘，可打开{' '}
                <a
                  onClick={() => navigate(`/lab/sensitivity?id=${res.data.session_id}`)}
                >
                  灵敏度判读
                </a>
              </span>
            ),
            duration: 6,
          });
        }
      }
      if (res.data.parsed_callstat != null) {
        const reg = res.data.results?.slice(-1)[0]?.registered;
        if (step.id === 'callstat' || step.id === 'wait_registration') {
          if (reg) message.success(`CALLSTAT=${res.data.parsed_callstat}，已驻网`);
          else if (res.data.parsed_callstat === 1) {
            message.warning('CALLSTAT=1（空闲未注册）→ 请执行 S9 后 S10→S12');
          } else {
            message.warning(`CALLSTAT=${res.data.parsed_callstat}，未驻网`);
          }
        }
      }
      await refreshStatus();
    } catch (e: any) {
      if (step.id === 'connect') {
        setConnected(false);
        setHost('');
      }
      message.error(e?.response?.data?.detail || e.message || '执行失败');
    } finally {
      setRunning(false);
    }
  };

  const handleConnect = () => runStep(steps.find((s) => s.id === 'connect')!, 0);

  const handleDisconnect = async () => {
    try {
      await api.post(`/lab/${instrumentId}/disconnect`);
      setConnected(false);
      message.success('已断开仪表');
    } catch {
      message.error('断开失败');
    }
  };

  const handleProbe = async () => {
    if (!customCmd.trim()) return;
    setRunning(true);
    try {
      const res = await api.post(`/lab/${instrumentId}/probe`, {
        command: customCmd.trim(),
        write_only: !customCmd.trim().endsWith('?'),
        timeout_s: 5,
      });
      appendLogs('probe', '自定义命令', [res.data.result]);
      message.success('命令已发送');
      await refreshStatus();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '发送失败');
    } finally {
      setRunning(false);
    }
  };

  const logColumns = [
    { title: '时间', dataIndex: 'time', width: 90 },
    { title: '步骤', dataIndex: 'step_title', width: 130 },
    {
      title: 'SCPI',
      dataIndex: 'command',
      render: (t: string) => <Text code>{t}</Text>,
    },
    {
      title: '响应',
      dataIndex: 'response',
      render: (t: string, r: LogRow) => (
        <Space>
          <Text type={r.ok ? undefined : 'danger'}>{t}</Text>
          {r.registered === true && <Tag color="green">驻网</Tag>}
          {r.registered === false && <Tag color="red">未驻网</Tag>}
          {r.parsed_bler != null && (
            <Tag color="blue">BLER {(r.parsed_bler * 100).toFixed(2)}%</Tag>
          )}
        </Space>
      ),
    },
    {
      title: '结果',
      dataIndex: 'ok',
      width: 70,
      render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
    },
  ];

  const setup = preview?.setup;
  const ulDlOffset = setup ? Number(setup.ul_channel) - Number(setup.dl_channel) : 18000;
  const mappedDlStart = Number(scanCfg.start_ul) - ulDlOffset;
  const mappedDlEnd = Number(scanCfg.end_ul) - ulDlOffset;

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h2 style={{ margin: 0 }}>实验室分步调试</h2>
          <Paragraph type="secondary" style={{ margin: '4px 0 0' }}>
            B3 BLER：单点流程 + TX(UL) 全信道扫描（起始/截至/步进）
          </Paragraph>
        </div>
        <Space>
          <Tag color={connected ? 'green' : 'default'}>
            {connected ? `已连接 ${host}` : '未连接'}
          </Tag>
          <Button
            icon={<DotChartOutlined />}
            onClick={() =>
              navigate(lastSessionId ? `/lab/sensitivity?id=${lastSessionId}` : '/lab/sensitivity')
            }
          >
            灵敏度判读
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => refreshStatus()}>刷新状态</Button>
          {connected ? (
            <Button icon={<DisconnectOutlined />} onClick={handleDisconnect}>断开</Button>
          ) : (
            <Button type="primary" icon={<ApiOutlined />} onClick={handleConnect} loading={running}>
              连接仪表
            </Button>
          )}
          {connected && (
            <Button icon={<ApiOutlined />} onClick={handleConnect} loading={running}>
              断开并重连
            </Button>
          )}
        </Space>
      </div>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="Desense BLER 流程"
        description={
          <>
            S7 起小区（注册）→ S9 等驻网 → <b>S10 CALLSA</b> → <b>S11 BLER 准备</b> →{' '}
            <b>S12 TPUT_BLER?</b> → <b>S13 扫功率</b>（跨越 5% 即停，插值灵敏度）→ <b>S14 全信道扫描</b>。
            B3 建议先验证：TX(UL) 19200~19949，步进 50。
            S14 每个信道会自动等驻网并 Start Call；手机需开机、插白卡、关闭飞行模式
          </>
        }
      />

      <Row gutter={16}>
        <Col span={8}>
          <Card title="参数" size="small" style={{ marginBottom: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <div>
                <Text type="secondary">仪表</Text>
                <Select
                  style={{ width: '100%', marginTop: 4 }}
                  value={instrumentId}
                  onChange={(v) => { setInstrumentId(v); refreshStatus(v); }}
                  options={instruments.map((i) => ({ value: i.id, label: i.name }))}
                />
              </div>
              <div>
                <Text type="secondary">频段</Text>
                <Select
                  style={{ width: '100%', marginTop: 4 }}
                  value={band}
                  onChange={setBand}
                  options={[{ value: 'B3', label: 'B3（先验证）' }]}
                />
              </div>
              <div>
                <Text type="secondary">手机 serial（adb devices）</Text>
                <Input
                  style={{ width: '100%', marginTop: 4 }}
                  value={phoneSerial}
                  onChange={(e) => setPhoneSerial(e.target.value)}
                  placeholder="00360365F000034"
                />
              </div>
              <div>
                <Text type="secondary">OLVL 注网功率 (dBm)</Text>
                <InputNumber
                  style={{ width: '100%', marginTop: 4 }}
                  value={instCfg.output_level_dbm}
                  onChange={(v) => setInstCfg({ ...instCfg, output_level_dbm: v ?? -55 })}
                />
              </div>
              <Row gutter={8}>
                <Col span={12}>
                  <Text type="secondary">UL 线损</Text>
                  <InputNumber
                    style={{ width: '100%', marginTop: 4 }}
                    value={instCfg.ext_loss.ul_db}
                    onChange={(v) => setInstCfg({
                      ...instCfg,
                      ext_loss: { ...instCfg.ext_loss, ul_db: v ?? 25 },
                    })}
                  />
                </Col>
                <Col span={12}>
                  <Text type="secondary">DL 线损</Text>
                  <InputNumber
                    style={{ width: '100%', marginTop: 4 }}
                    value={instCfg.ext_loss.dl_db}
                    onChange={(v) => setInstCfg({
                      ...instCfg,
                      ext_loss: { ...instCfg.ext_loss, dl_db: v ?? 25 },
                    })}
                  />
                </Col>
              </Row>
              <div>
                <Text type="secondary">BLER 扫功率（S13：起始 + 步进，跨越 5% 即停）</Text>
                <Row gutter={8} style={{ marginTop: 4 }}>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="起"
                      value={sweepCfg.start_dbm}
                      onChange={(v) => setSweepCfg({ ...sweepCfg, start_dbm: v ?? -85 })}
                    />
                  </Col>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="步进"
                      value={sweepCfg.step_db}
                      onChange={(v) => setSweepCfg({ ...sweepCfg, step_db: v ?? 2 })}
                    />
                  </Col>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="防抖"
                      min={2}
                      max={3}
                      step={1}
                      value={sweepCfg.debounce_repeat_count}
                      onChange={(v) => setSweepCfg({ ...sweepCfg, debounce_repeat_count: v ?? 3 })}
                    />
                  </Col>
                </Row>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  下限固定约 -120 dBm（仪表能力）；一般远未到此就会跨过 5%
                </Text>
              </div>
              <div>
                <Text type="secondary">全信道扫描（S14：按 TX/UL 信道号 EARFCN）</Text>
                <Row gutter={8} style={{ marginTop: 4 }}>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="起始TX信道"
                      min={0}
                      value={scanCfg.start_ul}
                      onChange={(v) => setScanCfg({ ...scanCfg, start_ul: Number(v ?? 19200) })}
                    />
                  </Col>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="截至TX信道"
                      min={0}
                      value={scanCfg.end_ul}
                      onChange={(v) => setScanCfg({ ...scanCfg, end_ul: Number(v ?? 19949) })}
                    />
                  </Col>
                  <Col span={8}>
                    <InputNumber
                      style={{ width: '100%' }}
                      addonBefore="步进"
                      min={1}
                      value={scanCfg.step}
                      onChange={(v) => setScanCfg({ ...scanCfg, step: Number(v ?? 50) })}
                    />
                  </Col>
                </Row>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  B3 参考范围：TX(UL) EARFCN 19200~19949（这是信道号，不是 MHz 频率）
                </Text>
                <br />
                <Text type="secondary" style={{ fontSize: 12 }}>
                  当前换算：DL = UL - {ulDlOffset}，即 DL {mappedDlStart} ~ {mappedDlEnd}
                </Text>
              </div>
            </Space>
          </Card>

          {setup && (
            <Card title="将下发的配置" size="small">
              <Descriptions column={1} size="small">
                <Descriptions.Item label="SIM">{setup.sim_model}</Descriptions.Item>
                <Descriptions.Item label="DLCHAN">{setup.dl_channel}</Descriptions.Item>
                <Descriptions.Item label="ULCHAN">{setup.ul_channel}</Descriptions.Item>
                <Descriptions.Item label="带宽">{setup.bandwidth_mhz} MHz</Descriptions.Item>
                <Descriptions.Item label="OLVL">{setup.output_level_dbm} dBm</Descriptions.Item>
                <Descriptions.Item label="线损 UL/DL">
                  {setup.ext_loss_ul_db} / {setup.ext_loss_dl_db} dB
                </Descriptions.Item>
              </Descriptions>
            </Card>
          )}
        </Col>

        <Col span={16}>
          {resumableRuns.length > 0 && (
            <Card title="断点续测（SQLite，默认保留测点）" size="small" style={{ marginBottom: 16 }}>
              <Table
                size="small"
                rowKey="test_run_id"
                pagination={false}
                dataSource={resumableRuns}
                columns={[
                  { title: 'Run', dataIndex: 'test_run_id', render: (v: string) => v.slice(0, 8) + '…' },
                  { title: '仪表', dataIndex: 'instrument_id', width: 100 },
                  { title: '状态', dataIndex: 'status', width: 90 },
                  { title: '未完成', dataIndex: 'incomplete_count', width: 80 },
                  {
                    title: '操作',
                    width: 100,
                    render: (_: unknown, r: { test_run_id: string }) => (
                      <Button
                        size="small"
                        type="link"
                        loading={resumeLoading === r.test_run_id}
                        disabled={!!resumeLoading || e2eRunning || phase3Running}
                        onClick={() => resumeLabRun(r.test_run_id)}
                      >
                        续测
                      </Button>
                    ),
                  },
                ]}
              />
            </Card>
          )}

          <Card title="Phase3 单信道 E2E（推荐）" size="small" style={{ marginBottom: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Text type="secondary">
                一键完成：手机基线 → 仪表配置/驻网 → 起呼 → SearchEngine 探底 → 输出 {'{sensitivity, bler}'}。
                无需先点下方分步按钮，会自动连接仪表。
              </Text>
              {!connected && (
                <Alert type="warning" showIcon message="仪表未连接 — 点击下面按钮将自动连接" />
              )}
              <Button
                type="primary"
                block
                size="large"
                loading={e2eRunning}
                disabled={e2eRunning || phase3Running}
                onClick={runChannelE2e}
              >
                单信道自动探底（约 3~8 分钟）
              </Button>
              {e2eResult && (
                <Alert
                  type="success"
                  showIcon
                  message={`结果: sensitivity=${e2eResult.sensitivity} dBm, bler=${e2eResult.bler}`}
                  description={
                    e2eResult.test_run_id ? (
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        test_run_id={e2eResult.test_run_id}
                        {e2eResult.task_record_id != null
                          ? ` · task_record_id=${e2eResult.task_record_id}`
                          : ''}
                        {' · '}
                        <a
                          href={`/api/lab/tasks/${e2eResult.task_record_id}/search-log`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          search-log
                        </a>
                      </Text>
                    ) : undefined
                  }
                />
              )}
            </Space>
          </Card>

          <Card title="Phase3 稳定性（10 次后台）" size="small" style={{ marginBottom: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Text type="secondary">
                连续 N 次 E2E，后台运行，判读页看进度；正式关门用（spread ≤ 2 dB）。
              </Text>
              <Row gutter={8}>
                <Col span={8}>
                  <InputNumber
                    style={{ width: '100%' }}
                    addonBefore="次数"
                    min={1}
                    max={20}
                    value={phase3Cfg.runs}
                    onChange={(v) => setPhase3Cfg({ ...phase3Cfg, runs: Number(v ?? 10) })}
                  />
                </Col>
                <Col span={8}>
                  <InputNumber
                    style={{ width: '100%' }}
                    addonBefore="波动≤"
                    min={0.5}
                    max={5}
                    step={0.5}
                    addonAfter="dB"
                    value={phase3Cfg.max_spread_db}
                    onChange={(v) => setPhase3Cfg({ ...phase3Cfg, max_spread_db: Number(v ?? 2) })}
                  />
                </Col>
                <Col span={8}>
                  <Button
                    type="primary"
                    block
                    loading={phase3Running}
                    disabled={e2eRunning || phase3Running}
                    onClick={runPhase3Acceptance}
                  >
                    开始稳定性验收
                  </Button>
                </Col>
              </Row>
              {phase3Progress && phase3Running && (
                <Alert type="info" showIcon message={phase3Progress} />
              )}
              <Text type="secondary" style={{ fontSize: 12 }}>
                使用左侧 S13 扫功率参数（子帧 {sweepCfg.measurements_per_step}、防抖 {sweepCfg.debounce_repeat_count}）。
                预计 {phase3Cfg.runs} 轮约 {Math.round(phase3Cfg.runs * 5)}~{Math.round(phase3Cfg.runs * 8)} 分钟。
              </Text>
            </Space>
          </Card>

          <Card title="分步执行（高级调试）" size="small" style={{ marginBottom: 16 }}>
            <Steps
              direction="vertical"
              size="small"
              current={currentStep}
              items={steps.map((step, index) => ({
                title: step.title,
                description: step.description,
                status: index < currentStep ? 'finish' : index === currentStep ? 'process' : 'wait',
              }))}
            />
            <div style={{ marginTop: 16 }}>
              <Space wrap>
                {steps.map((step, index) => (
                  <Button
                    key={step.id}
                    icon={<PlayCircleOutlined />}
                    loading={running}
                    onClick={() => runStep(step, index)}
                  >
                    {step.title}
                  </Button>
                ))}
              </Space>
            </div>
          </Card>

          <Card title="自定义 SCPI" size="small" style={{ marginBottom: 16 }}>
            <Space.Compact style={{ width: '100%' }}>
              <Input
                value={customCmd}
                onChange={(e) => setCustomCmd(e.target.value)}
                placeholder="例如 CALLSTAT?"
              />
              <Button type="primary" onClick={handleProbe} loading={running} disabled={!connected}>
                发送
              </Button>
            </Space.Compact>
          </Card>

          <Card title="SCPI 日志" size="small">
            <Table
              size="small"
              columns={logColumns}
              dataSource={logs}
              pagination={{ pageSize: 8 }}
              locale={{ emptyText: '执行步骤后在此显示 SCPI 与响应' }}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
}
