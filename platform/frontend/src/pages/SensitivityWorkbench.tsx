import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Row,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import { ReloadOutlined, ExperimentOutlined, DownloadOutlined } from '@ant-design/icons';
import ReactECharts from 'echarts-for-react';
import api from '../api/client';

const { Text, Title } = Typography;

interface SessionBrief {
  id: string;
  kind?: string;
  title?: string;
  band?: string;
  instrument_id?: string;
  created_at?: string;
  sensitivity_dbm?: number | null;
  sensitivity_rsrp_report?: number | null;
  parsed_bler?: number | null;
  judge_hint?: string;
  floor_hit?: boolean;
  passed?: boolean;
  spread_db?: number | null;
  runs?: number;
}

interface SweepPoint {
  power_dbm: number;
  bler: number;
  subframes?: number;
  callstat?: number | null;
  registered?: boolean;
  rsrp_report?: number | null;
  rsrp_raw?: string | null;
  stage?: string;
  fine_debounced?: boolean;
  samples?: number[];
  all_fail?: boolean;
  has_pass?: boolean;
  bler_avg?: number;
}

interface SessionDetail {
  id: string;
  kind?: string;
  title?: string;
  band?: string;
  instrument_id?: string;
  created_at?: string;
  output_level_dbm?: number;
  measurements_per_step?: number;
  target_bler?: number;
  sweep_start_dbm?: number;
  sweep_stop_dbm?: number;
  sweep_step_db?: number;
  sensitivity_dbm?: number | null;
  sensitivity_rsrp_report?: number | null;
  achieved_bler?: number | null;
  parsed_bler?: number | null;
  raw_response?: string;
  measurement_time_s?: number;
  summary?: string;
  test_run_id?: string;
  task_record_id?: number;
  result_id?: number;
  sweep_data?: SweepPoint[];
  channel_scan_start_ul?: number;
  channel_scan_end_ul?: number;
  channel_scan_step?: number;
  channel_results?: Array<{
    dl_channel: number;
    ul_channel: number;
    ok: boolean;
    sensitivity_dbm?: number | null;
    sensitivity_rsrp_report?: number | null;
    achieved_bler?: number | null;
    points?: number;
    measurement_time_s?: number;
    error?: string;
    registered?: boolean;
    callstat?: number | null;
  }>;
  analysis?: {
    point_count?: number;
    all_near_100pct?: boolean;
    all_below_target?: boolean;
    crosses_target?: boolean;
    floor_hit?: boolean;
    judge_hint?: string;
    target_bler?: number;
    sensitivity_rsrp_report?: number | null;
  };
  status?: string;
  passed?: boolean;
  runs?: number;
  max_spread_db?: number;
  batch_time_s?: number;
  steps?: Array<Record<string, unknown>>;
  phone_serial?: string;
  dl_channel?: number;
  ul_channel?: number;
  stats?: {
    runs?: number;
    success_count?: number;
    min_dbm?: number;
    max_dbm?: number;
    spread_db?: number;
    stdev_db?: number;
    avg_time_s?: number;
    max_spread_db?: number;
  };
  run_results?: Array<{
    run: number;
    ok: boolean;
    sensitivity?: number;
    bler?: number;
    measurement_time_s?: number;
    child_session_id?: string;
    point_count?: number;
    error?: string;
    steps?: Array<Record<string, unknown>>;
  }>;
}

function kindTag(kind?: string) {
  if (kind === 'phase3_acceptance') return <Tag color="magenta">Phase3 稳定性</Tag>;
  if (kind === 'channel_e2e') return <Tag color="green">单信道 E2E</Tag>;
  if (kind === 'bler_sweep') return <Tag color="purple">扫功率 S13</Tag>;
  if (kind === 'band_channel_scan') return <Tag color="geekblue">全信道 S14</Tag>;
  if (kind === 'bler_once') return <Tag color="blue">单点 S12</Tag>;
  return <Tag>{kind || '-'}</Tag>;
}

export default function SensitivityWorkbench() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const selectedId = searchParams.get('id') || '';

  const [list, setList] = useState<SessionBrief[]>([]);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [loadingList, setLoadingList] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const loadList = useCallback(async () => {
    setLoadingList(true);
    try {
      const res = await api.get('/lab/sessions', { params: { limit: 50 } });
      setList(res.data || []);
      if (!selectedId && res.data?.length) {
        setSearchParams({ id: res.data[0].id }, { replace: true });
      }
    } catch {
      message.error('加载测量会话列表失败');
    } finally {
      setLoadingList(false);
    }
  }, [selectedId, setSearchParams]);

  const loadDetail = useCallback(async (id: string) => {
    if (!id) {
      setDetail(null);
      return;
    }
    setLoadingDetail(true);
    try {
      const res = await api.get(`/lab/sessions/${id}`);
      setDetail(res.data);
    } catch {
      setDetail(null);
      message.error('加载会话详情失败');
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    loadDetail(selectedId);
  }, [selectedId, loadDetail]);

  const sweep = detail?.sweep_data || [];
  const target = detail?.target_bler ?? 0.05;
  const critical = useMemo(() => {
    if (!sweep.length) {
      return {
        passPoint: null as SweepPoint | null,
        failPoint: null as SweepPoint | null,
      };
    }
    const passCandidates = sweep.filter((p) => Number(p.bler) < target);
    const failCandidates = sweep.filter((p) => Number(p.bler) >= target);
    const passPoint = passCandidates.length ? passCandidates[passCandidates.length - 1] : null;
    const failPoint = failCandidates.length ? failCandidates[0] : null;
    return { passPoint, failPoint };
  }, [sweep, target]);

  const chartOption = useMemo(() => {
    if (!sweep.length) return null;
    return {
      tooltip: {
        trigger: 'axis',
        formatter: (params: any) => {
          const p = params?.[0];
          if (!p) return '';
          const pt = sweep[p.dataIndex];
          const extra =
            pt?.callstat != null ? `<br/>CALLSTAT: ${pt.callstat}` : '';
          const rsrp =
            pt?.rsrp_report != null
              ? `<br/>RSRP 报告值: ${Number(pt.rsrp_report).toFixed(1)}`
              : '';
          return `功率: ${p.name} dBm<br/>BLER: ${(Number(p.value) * 100).toFixed(2)}%${rsrp}${extra}`;
        },
      },
      legend: { data: ['BLER', '目标'] },
      grid: { left: 70, right: 40, top: 40, bottom: 50 },
      xAxis: {
        type: 'category',
        name: 'OLVL (dBm)',
        nameLocation: 'middle',
        nameGap: 28,
        data: sweep.map((p) => Number(p.power_dbm).toFixed(1)),
      },
      yAxis: {
        type: 'value',
        name: 'BLER',
        min: 0,
        max: 1,
        axisLabel: { formatter: (v: number) => `${(v * 100).toFixed(0)}%` },
      },
      series: [
        {
          name: 'BLER',
          type: 'line',
          data: sweep.map((p) => p.bler),
          smooth: true,
          symbolSize: 8,
          areaStyle: { opacity: 0.15 },
          markLine: detail?.sensitivity_dbm != null
            ? {
                symbol: 'none',
                data: [
                  {
                    xAxis: Number(detail.sensitivity_dbm).toFixed(1),
                    name: '灵敏度',
                    lineStyle: { color: '#1677ff', type: 'dashed' },
                    label: { formatter: `灵敏度 ${Number(detail.sensitivity_dbm).toFixed(1)}` },
                  },
                ],
              }
            : undefined,
        },
        {
          name: '目标',
          type: 'line',
          data: sweep.map(() => target),
          symbol: 'none',
          lineStyle: { type: 'dashed', color: '#ff4d4f', width: 2 },
        },
      ],
    };
  }, [sweep, target, detail?.sensitivity_dbm]);

  const pointColumns = [
    {
      title: '功率 (dBm)',
      dataIndex: 'power_dbm',
      width: 110,
      render: (v: number) => v?.toFixed?.(1) ?? v,
    },
    {
      title: 'BLER',
      dataIndex: 'bler',
      width: 100,
      render: (v: number) => {
        const pct = (v * 100).toFixed(2);
        const color = v <= target ? 'green' : v >= 0.99 ? 'red' : 'orange';
        return <Tag color={color}>{pct}%</Tag>;
      },
    },
      {
        title: '防抖',
        dataIndex: 'fine_debounced',
        width: 80,
        render: (v: boolean | undefined, r: SweepPoint) => {
          if (v === true) return <Tag color="orange">已防抖</Tag>;
          if (v === false) return <Tag>单次</Tag>;
          if (r.samples?.length) return <Tag color="orange">已防抖</Tag>;
          return '-';
        },
      },
      {
        title: '阶段',
      dataIndex: 'stage',
      width: 140,
      render: (v: string | undefined) => {
        if (!v) return '-';
        if (v === 'first_fail_confirm') return <Tag color="gold">首个Fail确认</Tag>;
        if (v === 'binary') return <Tag color="purple">二分回退</Tag>;
        if (v === 'fine' || v === 'fine_from_first_fail') return <Tag color="cyan">0.1细探</Tag>;
        return <Tag>{v}</Tag>;
      },
    },
    {
      title: 'RSRP 报告值',
      dataIndex: 'rsrp_report',
      width: 110,
      render: (v: number | null | undefined, r: SweepPoint) => {
        if (v == null) return '-';
        return `${Number(v).toFixed(1)}`;
      },
    },
    {
      title: '防抖样本',
      dataIndex: 'samples',
      width: 180,
      render: (v: number[] | undefined) => {
        if (!v || !v.length) return '-';
        return v.map((x) => `${(x * 100).toFixed(2)}%`).join(' / ');
      },
    },
    {
      title: '防抖结论',
      key: 'debounce',
      width: 100,
      render: (_: unknown, r: SweepPoint) => {
        if (r.all_fail === true) return <Tag color="red">全Fail</Tag>;
        if (r.has_pass === true) return <Tag color="green">含Pass</Tag>;
        return '-';
      },
    },
    {
      title: '相对目标',
      key: 'vs',
      width: 100,
      render: (_: unknown, r: SweepPoint) =>
        r.bler <= target ? (
          <Text type="success">≤ 目标</Text>
        ) : (
          <Text type="warning">&gt; 目标</Text>
        ),
    },
    {
      title: '样本',
      dataIndex: 'subframes',
      width: 80,
      render: (v: number) => v ?? '-',
    },
    {
      title: 'CALLSTAT',
      dataIndex: 'callstat',
      width: 90,
      render: (v: number | null | undefined) => (v == null ? '-' : v),
    },
  ];

  const listColumns = [
    {
      title: '时间',
      dataIndex: 'created_at',
      width: 170,
      render: (t: string) => (t ? t.replace('T', ' ').slice(0, 19) : '-'),
    },
    {
      title: '类型',
      dataIndex: 'kind',
      width: 110,
      render: (k: string) => kindTag(k),
    },
    { title: '频段', dataIndex: 'band', width: 70 },
    {
      title: '结果',
      key: 'result',
      render: (_: unknown, r: SessionBrief) => {
        if (r.sensitivity_dbm != null) {
          return (
            <Space>
              <Text>{Number(r.sensitivity_dbm).toFixed(1)} dBm</Text>
              {r.sensitivity_rsrp_report != null && (
                <Tag color="cyan">RSRP {Number(r.sensitivity_rsrp_report).toFixed(1)}</Tag>
              )}
              {r.floor_hit && <Tag color="orange">贴下限</Tag>}
            </Space>
          );
        }
        if (r.kind === 'phase3_acceptance') {
          return (
            <Space>
              <Tag color={r.passed ? 'green' : 'red'}>{r.passed ? 'PASS' : 'FAIL'}</Tag>
              {r.spread_db != null && <Text>spread {Number(r.spread_db).toFixed(2)} dB</Text>}
              {r.runs != null && <Text type="secondary">×{r.runs}</Text>}
            </Space>
          );
        }
        if (r.kind === 'band_channel_scan') {
          return <Tag color="geekblue">查看信道结果</Tag>;
        }
        if (r.parsed_bler != null) {
          return `${(Number(r.parsed_bler) * 100).toFixed(2)}%`;
        }
        return '-';
      },
    },
  ];

  const analysis = detail?.analysis;
  const channelResults = detail?.channel_results || [];
  const phase3Runs = detail?.run_results || [];
  const phase3Stats = detail?.stats;

  const phase3ChartOption = useMemo(() => {
    const okRuns = phase3Runs.filter((r) => r.ok && r.sensitivity != null);
    if (!okRuns.length) return null;
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 60, right: 30, top: 40, bottom: 40 },
      xAxis: {
        type: 'category',
        name: '轮次',
        data: okRuns.map((r) => `#${r.run}`),
      },
      yAxis: { type: 'value', name: '灵敏度 (dBm)' },
      series: [
        {
          name: 'sensitivity',
          type: 'line',
          data: okRuns.map((r) => r.sensitivity),
          symbolSize: 10,
          markLine: phase3Stats?.spread_db != null && phase3Stats.min_dbm != null
            ? {
                symbol: 'none',
                data: [
                  { yAxis: phase3Stats.min_dbm, name: 'min', lineStyle: { type: 'dashed', color: '#52c41a' } },
                  { yAxis: phase3Stats.max_dbm, name: 'max', lineStyle: { type: 'dashed', color: '#ff4d4f' } },
                ],
              }
            : undefined,
        },
      ],
    };
  }, [phase3Runs, phase3Stats]);

  const phase3Columns = [
    { title: '轮次', dataIndex: 'run', width: 70 },
    {
      title: 'sensitivity',
      dataIndex: 'sensitivity',
      width: 110,
      render: (v: number | undefined, r: any) => (r.ok && v != null ? `${Number(v).toFixed(2)} dBm` : '-'),
    },
    {
      title: 'bler',
      dataIndex: 'bler',
      width: 100,
      render: (v: number | undefined, r: any) => (r.ok && v != null ? `${(Number(v) * 100).toFixed(2)}%` : '-'),
    },
    {
      title: '耗时',
      dataIndex: 'measurement_time_s',
      width: 80,
      render: (v: number | undefined) => (v != null ? `${Math.round(v)}s` : '-'),
    },
    {
      title: '点数',
      dataIndex: 'point_count',
      width: 70,
      render: (v: number | undefined, r: any) => (r.ok ? v ?? '-' : '-'),
    },
    {
      title: '曲线',
      key: 'curve',
      width: 90,
      render: (_: unknown, r: any) =>
        r.child_session_id ? (
          <Link to={`/lab/sensitivity?id=${r.child_session_id}`}>查看</Link>
        ) : (
          '-'
        ),
    },
    {
      title: '结果',
      dataIndex: 'ok',
      width: 80,
      render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
    },
    {
      title: '错误',
      dataIndex: 'error',
      render: (v: string | undefined) => v || '-',
    },
  ];

  const channelColumns = [
    { title: 'DLCHAN', dataIndex: 'dl_channel', width: 90 },
    { title: 'ULCHAN', dataIndex: 'ul_channel', width: 90 },
    {
      title: '灵敏度',
      dataIndex: 'sensitivity_dbm',
      width: 120,
      render: (v: number | null | undefined, r: any) => (r.ok && v != null ? `${Number(v).toFixed(1)} dBm` : '-'),
    },
    {
      title: 'RSRP 报告值',
      dataIndex: 'sensitivity_rsrp_report',
      width: 120,
      render: (v: number | null | undefined, r: any) => (r.ok && v != null ? Number(v).toFixed(1) : '-'),
    },
    {
      title: '末端 BLER',
      dataIndex: 'achieved_bler',
      width: 100,
      render: (v: number | null | undefined, r: any) => (r.ok && v != null ? `${(Number(v) * 100).toFixed(2)}%` : '-'),
    },
    {
      title: '点数',
      dataIndex: 'points',
      width: 80,
      render: (v: number | undefined, r: any) => (r.ok ? v ?? '-' : '-'),
    },
    {
      title: 'CALLSTAT',
      dataIndex: 'callstat',
      width: 90,
      render: (v: number | null | undefined) => (v == null ? '-' : v),
    },
    {
      title: '结果',
      dataIndex: 'ok',
      width: 80,
      render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
    },
    {
      title: '错误',
      dataIndex: 'error',
      render: (v: string | undefined) => v || '-',
    },
  ];

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <Title level={3} style={{ margin: 0 }}>
            灵敏度探底 / 判读
          </Title>
          <Text type="secondary">
            Lab S12/S13 自动落盘；曲线 + 逐点表，方便判断是否真实有效
          </Text>
        </div>
        <Space>
          {detail?.task_record_id != null && (
            <Button
              icon={<DownloadOutlined />}
              onClick={() =>
                window.open(`/api/export/task/${detail.task_record_id}/search_log.csv`, '_blank')
              }
            >
              导出 SQLite 探底点 CSV
            </Button>
          )}
          {detail?.test_run_id && (
            <Button
              icon={<DownloadOutlined />}
              onClick={() =>
                window.open(`/api/export/run/${detail.test_run_id}/search_log.csv`, '_blank')
              }
            >
              导出批次 CSV
            </Button>
          )}
          {selectedId && (
            <Button
              icon={<DownloadOutlined />}
              onClick={() => window.open(`/api/lab/sessions/${selectedId}/critical-csv`, '_blank')}
            >
              导出临界区CSV
            </Button>
          )}
          <Button icon={<ReloadOutlined />} onClick={() => { loadList(); if (selectedId) loadDetail(selectedId); }}>
            刷新
          </Button>
          <Button type="primary" icon={<ExperimentOutlined />} onClick={() => navigate('/lab')}>
            回到实验室调试
          </Button>
        </Space>
      </div>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="怎么用"
        description={
          <>
            在 <Link to="/lab">/lab</Link> 跑完 <b>S12</b>、<b>S13</b>、<b>Phase3 验收</b> 或 <b>S14</b> 后，结果会出现在左侧列表。
            S13 / Phase3 每轮曲线含粗扫/二分/精扫阶段；点击子轮「查看」可看 BLER–功率曲线。
          </>
        }
      />

      <Row gutter={16}>
        <Col span={8}>
          <Card title="测量会话" size="small" loading={loadingList}>
            {list.length === 0 ? (
              <Empty description="还没有会话。请先去实验室调试跑 S12/S13。" />
            ) : (
              <Table
                size="small"
                rowKey="id"
                pagination={{ pageSize: 8, size: 'small' }}
                dataSource={list}
                columns={listColumns}
                rowClassName={(r) => (r.id === selectedId ? 'ant-table-row-selected' : '')}
                onRow={(r) => ({
                  onClick: () => setSearchParams({ id: r.id }),
                  style: { cursor: 'pointer' },
                })}
              />
            )}
          </Card>
        </Col>

        <Col span={16}>
          {!selectedId ? (
            <Card><Empty description="选择左侧一条会话" /></Card>
          ) : (
            <Space direction="vertical" style={{ width: '100%' }} size={16}>
              <Card title={detail?.title || '会话详情'} size="small" loading={loadingDetail}>
                <Descriptions size="small" column={3}>
                  <Descriptions.Item label="类型">{kindTag(detail?.kind)}</Descriptions.Item>
                  <Descriptions.Item label="频段">{detail?.band}</Descriptions.Item>
                  <Descriptions.Item label="仪表">{detail?.instrument_id}</Descriptions.Item>
                  <Descriptions.Item label="时间">{detail?.created_at}</Descriptions.Item>
                  {detail?.test_run_id && (
                    <Descriptions.Item label="TestRun">
                      <Text copyable={{ text: detail.test_run_id }}>{detail.test_run_id.slice(0, 8)}…</Text>
                    </Descriptions.Item>
                  )}
                  {detail?.task_record_id != null && (
                    <Descriptions.Item label="Task ID">{detail.task_record_id}</Descriptions.Item>
                  )}
                  <Descriptions.Item label="目标 BLER">
                    {((detail?.target_bler ?? 0.05) * 100).toFixed(0)}%
                  </Descriptions.Item>
                  <Descriptions.Item label="样本数">{detail?.measurements_per_step ?? '-'}</Descriptions.Item>
                  {detail?.kind === 'phase3_acceptance' && (
                    <>
                      <Descriptions.Item label="验收结果">
                        <Tag color={detail.passed ? 'green' : 'red'}>
                          {detail.passed ? 'PASS' : 'FAIL'}
                        </Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="轮次">{detail.runs ?? '-'}</Descriptions.Item>
                      <Descriptions.Item label="波动 spread">
                        {phase3Stats?.spread_db != null
                          ? `${phase3Stats.spread_db} dB（≤ ${detail.max_spread_db ?? 2}）`
                          : '-'}
                      </Descriptions.Item>
                      <Descriptions.Item label="灵敏度范围">
                        {phase3Stats?.min_dbm != null
                          ? `${phase3Stats.min_dbm} ~ ${phase3Stats.max_dbm} dBm`
                          : '-'}
                      </Descriptions.Item>
                      <Descriptions.Item label="平均耗时">
                        {phase3Stats?.avg_time_s != null ? `${phase3Stats.avg_time_s}s/轮` : '-'}
                      </Descriptions.Item>
                      <Descriptions.Item label="总耗时">
                        {detail.batch_time_s != null ? `${detail.batch_time_s}s` : '-'}
                      </Descriptions.Item>
                    </>
                  )}
                  {(detail?.kind === 'bler_sweep' || detail?.kind === 'channel_e2e') && (
                    <>
                      <Descriptions.Item label="扫频">
                        起 {detail.sweep_start_dbm} / 步进 {detail.sweep_step_db}
                        （下限约 -120，跨 5% 即停）
                      </Descriptions.Item>
                      <Descriptions.Item label="灵敏度">
                        <Text strong>
                          {detail.sensitivity_dbm != null
                            ? `${Number(detail.sensitivity_dbm).toFixed(2)} dBm`
                            : '-'}
                        </Text>
                      </Descriptions.Item>
                      <Descriptions.Item label="灵敏度点 RSRP">
                        <Text strong>
                          {detail.sensitivity_rsrp_report != null
                            ? `${Number(detail.sensitivity_rsrp_report).toFixed(1)}`
                            : '-'}
                        </Text>
                      </Descriptions.Item>
                      <Descriptions.Item label="末端 BLER">
                        {detail.achieved_bler != null
                          ? `${(Number(detail.achieved_bler) * 100).toFixed(2)}%`
                          : '-'}
                      </Descriptions.Item>
                      <Descriptions.Item label="临界 PASS 点">
                        {critical.passPoint
                          ? `${Number(critical.passPoint.power_dbm).toFixed(1)} dBm / BLER ${(Number(critical.passPoint.bler) * 100).toFixed(2)}%`
                          : '-'}
                      </Descriptions.Item>
                      <Descriptions.Item label="临界 FAIL 点">
                        {critical.failPoint
                          ? `${Number(critical.failPoint.power_dbm).toFixed(1)} dBm / BLER ${(Number(critical.failPoint.bler) * 100).toFixed(2)}%`
                          : '-'}
                      </Descriptions.Item>
                    </>
                  )}
                  {detail?.kind === 'bler_once' && (
                    <>
                      <Descriptions.Item label="OLVL">{detail.output_level_dbm} dBm</Descriptions.Item>
                      <Descriptions.Item label="BLER">
                        <Text strong>
                          {detail.parsed_bler != null
                            ? `${(Number(detail.parsed_bler) * 100).toFixed(2)}%`
                            : '-'}
                        </Text>
                      </Descriptions.Item>
                      <Descriptions.Item label="原始返回">
                        <Text code>{detail.raw_response || '-'}</Text>
                      </Descriptions.Item>
                    </>
                  )}
                  {detail?.kind === 'band_channel_scan' && (
                    <>
                      <Descriptions.Item label="扫描范围">
                        TX(UL) {detail.channel_scan_start_ul} → {detail.channel_scan_end_ul} / 步进 {detail.channel_scan_step}
                      </Descriptions.Item>
                      <Descriptions.Item label="信道数">{channelResults.length}</Descriptions.Item>
                      <Descriptions.Item label="成功数">
                        {channelResults.filter((x) => x.ok).length}/{channelResults.length}
                      </Descriptions.Item>
                    </>
                  )}
                </Descriptions>

                {analysis?.judge_hint && (
                  <Alert
                    style={{ marginTop: 12 }}
                    type={
                      analysis.all_near_100pct
                        ? 'error'
                        : analysis.floor_hit
                          ? 'warning'
                          : analysis.crosses_target
                            ? 'success'
                            : 'info'
                    }
                    showIcon
                    message="判读提示"
                    description={analysis.judge_hint}
                  />
                )}

                {detail?.summary && (
                  <ParagraphHint text={detail.summary} />
                )}
              </Card>

              {detail?.kind === 'phase3_acceptance' && (
                <>
                  <Card title="多轮灵敏度趋势" size="small" loading={loadingDetail}>
                    {phase3ChartOption ? (
                      <ReactECharts style={{ height: 280 }} option={phase3ChartOption} />
                    ) : (
                      <Empty description="无成功轮次" />
                    )}
                  </Card>
                  <Card title="逐轮结果 {sensitivity, bler}" size="small" loading={loadingDetail}>
                    <Table
                      size="small"
                      rowKey="run"
                      pagination={false}
                      dataSource={phase3Runs}
                      columns={phase3Columns}
                    />
                  </Card>
                </>
              )}
              {(detail?.kind === 'bler_sweep' || detail?.kind === 'channel_e2e') && (
                <>
                  {detail?.kind === 'channel_e2e' && (detail.steps?.length ?? 0) > 0 && (
                    <Card title="E2E 步骤审计" size="small" loading={loadingDetail}>
                      <Table
                        size="small"
                        rowKey={(r: any) => r.step}
                        pagination={false}
                        dataSource={detail.steps as any[]}
                        columns={[
                          { title: '步骤', dataIndex: 'step', width: 140 },
                          {
                            title: '结果',
                            dataIndex: 'ok',
                            width: 80,
                            render: (ok: boolean) => <Tag color={ok ? 'green' : 'red'}>{ok ? 'OK' : 'FAIL'}</Tag>,
                          },
                          {
                            title: '详情',
                            key: 'info',
                            render: (_: unknown, r: any) => {
                              const { step, ok, ...rest } = r;
                              const txt = Object.entries(rest)
                                .map(([k, v]) => `${k}=${v}`)
                                .join(' ');
                              return txt || '-';
                            },
                          },
                        ]}
                      />
                    </Card>
                  )}
                  <Card title="BLER–功率曲线" size="small" loading={loadingDetail}>
                    {chartOption ? (
                      <ReactECharts style={{ height: 360 }} option={chartOption} />
                    ) : (
                      <Empty description="无扫功率点" />
                    )}
                  </Card>
                  <Card title="逐点数据" size="small" loading={loadingDetail}>
                    <Table
                      size="small"
                      rowKey={(_, i) => String(i)}
                      pagination={false}
                      dataSource={sweep}
                      columns={pointColumns}
                    />
                  </Card>
                </>
              )}
              {detail?.kind === 'band_channel_scan' && (
                <Card title="全信道结果" size="small" loading={loadingDetail}>
                  <Table
                    size="small"
                    rowKey={(r) => `${r.dl_channel}-${r.ul_channel}`}
                    pagination={{ pageSize: 10, size: 'small' }}
                    dataSource={channelResults}
                    columns={channelColumns}
                  />
                </Card>
              )}
            </Space>
          )}
        </Col>
      </Row>
    </div>
  );
}

function ParagraphHint({ text }: { text: string }) {
  return (
    <div style={{ marginTop: 8 }}>
      <Text type="secondary">{text}</Text>
    </div>
  );
}
