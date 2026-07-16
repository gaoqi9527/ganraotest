import { useParams, useNavigate } from 'react-router-dom';
import { Button, Card, Table, Tag, Descriptions, message, Modal, Badge } from 'antd';
import { ArrowLeftOutlined, DownloadOutlined } from '@ant-design/icons';
import { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import api from '../api/client';

const statusMap: Record<string, { color: string; label: string }> = {
  completed: { color: 'green', label: '已完成' },
  running: { color: 'blue', label: '运行中' },
  failed: { color: 'red', label: '失败' },
  cancelled: { color: 'orange', label: '已取消' },
  pending: { color: 'default', label: '等待中' },
};

export default function ResultsViewer() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const [summary, setSummary] = useState<any[]>([]);
  const [run, setRun] = useState<any>({});
  const [loading, setLoading] = useState(true);
  const [rerunning, setRerunning] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [resumingWithFailed, setResumingWithFailed] = useState(false);
  const [selectedLabel, setSelectedLabel] = useState<string | null>(null);
  const [sweepData, setSweepData] = useState<any>(null);
  const [failedPoints, setFailedPoints] = useState<number | null>(null);
  const [tasks, setTasks] = useState<any[]>([]);

  useEffect(() => {
    if (!runId) return;
    Promise.all([
      api.get(`/test-runs/${runId}`),
      api.get(`/results/run/${runId}/summary`),
    ]).then(([r, s]) => {
      setRun(r.data);
      setSummary(s.data);
    }).catch(() => message.error('加载结果失败'))
      .finally(() => setLoading(false));

    api.get(`/test-runs/${runId}/failed-points-count`)
      .then((r) => setFailedPoints(r.data?.failed_points ?? 0))
      .catch(() => setFailedPoints(null));

    api.get(`/test-runs/${runId}/tasks`)
      .then((r) => setTasks(r.data || []))
      .catch(() => setTasks([]));
  }, [runId]);

  const handleExport = () => {
    window.open(`/api/export/run/${runId}`, '_blank');
  };

  const handleRerunFailed = async () => {
    if (!runId) return;
    setRerunning(true);
    try {
      const res = await api.post(`/test-runs/${runId}/rerun-failed`);
      const newRunId = res.data?.id;
      if (!newRunId) {
        message.error('重跑失败：未返回新任务 ID');
        return;
      }
      message.success(`已创建重跑任务：${String(newRunId).slice(0, 8)}`);
      navigate(`/monitor/${newRunId}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '重跑失败点启动失败');
    } finally {
      setRerunning(false);
    }
  };

  const handleResumePending = async (includeFailed = false) => {
    if (!runId) return;
    const resumableCount = includeFailed ? resumableWithFailed : resumableWithoutFailed;
    const ok = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: includeFailed ? '确认继续未完成任务（含失败）？' : '确认继续未完成任务？',
        content: includeFailed
          ? `将继续 ${resumableCount} 个任务点（未完成 ${unfinishedCount}，失败 ${failTaskCount}）。`
          : `将继续 ${resumableCount} 个未完成任务点。`,
        okText: '继续',
        cancelText: '取消',
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!ok) return;

    if (includeFailed) {
      setResumingWithFailed(true);
    } else {
      setResuming(true);
    }
    try {
      const res = await api.post(`/test-runs/${runId}/resume`, null, { params: { include_failed: includeFailed } });
      const totalToRun = res.data?.total_to_run;
      message.success(
        includeFailed
          ? `已继续任务（含失败点），本次执行 ${totalToRun ?? resumableCount} 个点`
          : `已继续未完成任务，本次执行 ${totalToRun ?? resumableCount} 个点`
      );
      navigate(`/monitor/${runId}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '继续任务失败');
    } finally {
      if (includeFailed) {
        setResumingWithFailed(false);
      } else {
        setResuming(false);
      }
    }
  };

  const handleViewSweep = async (band: string, channelLabel: string, scenario: string) => {
    setSelectedLabel(`${band}-${channelLabel} / ${scenario}`);
    const res = await api.get(`/results/run/${runId}`);
    const match = res.data.find((r: any) =>
      r.band === band && (r.channel_label || 'M') === channelLabel && r.scenario === scenario
    );
    if (match?.sweep_data_json) {
      setSweepData(JSON.parse(match.sweep_data_json));
    } else {
      setSweepData(null);
    }
  };

  const columns = [
    { title: '制式', dataIndex: 'technology', key: 'tech', width: 60 },
    { title: '频段', dataIndex: 'band', key: 'band', width: 60 },
    { title: '信道', dataIndex: 'channel_label', key: 'channel_label', width: 70, render: (v: string) => v || 'M' },
    { title: '各场景 Desense 值', key: 'scenarios',
      render: (_: any, r: any) => Object.entries(r.scenarios).map(([name, data]: [string, any]) => {
        const val = data.desense_db;
        let color = 'default';
        let text = 'N/A';
        if (data.attach_status === 'ATTACH_FAIL') {
          color = 'red';
          text = 'ATTACH_FAIL';
        } else if (data.attach_status === 'MEASUREMENT_FAIL') {
          color = 'red';
          text = 'MEAS_FAIL';
        } else if (data.floor_hit) {
          color = 'orange';
          text = 'FLOOR_HIT';
        } else if (val !== undefined && val !== null) {
          text = `${val > 0 ? '+' : ''}${val.toFixed(1)} dB`;
          color = val > -1 ? 'green' : val > -3 ? 'orange' : 'red';
        }
        return (
          <Tag key={name} color={color} style={{ cursor: 'pointer', margin: 2 }}
            onClick={() => handleViewSweep(r.band, r.channel_label || 'M', name)}>
            {name}: {text}
          </Tag>
        );
      }),
    },
  ];

  const statusInfo = statusMap[run.status] || { color: 'default', label: run.status };
  const failTaskCount = tasks.filter((t) => t.status === 'fail').length;
  const unfinishedCount = tasks.filter((t) => t.status === 'pending' || t.status === 'running').length;
  const resumableWithoutFailed = unfinishedCount;
  const resumableWithFailed = unfinishedCount + failTaskCount;
  const taskColumns = [
    { title: 'Band', dataIndex: 'band', key: 'band', width: 70 },
    { title: '信道', dataIndex: 'channel_label', key: 'channel', width: 60, render: (v: string) => v || 'M' },
    { title: '场景', dataIndex: 'scenario', key: 'scenario', width: 120 },
    { title: '迭代', dataIndex: 'iteration', key: 'iteration', width: 60 },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (v: string) => {
        const color = v === 'pass' ? 'green' : v === 'fail' ? 'red' : v === 'running' ? 'blue' : 'default';
        return <Tag color={color}>{v}</Tag>;
      },
    },
    { title: '重试', dataIndex: 'retry_count', key: 'retry', width: 60 },
    { title: '失败原因', dataIndex: 'failure_reason', key: 'reason' },
  ];

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 16 }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/')}>返回</Button>
        <h2 style={{ margin: 0 }}>测试结果 - {runId?.slice(0, 8)}</h2>
        <Button
          type="primary"
          ghost
          loading={rerunning}
          disabled={failedPoints === 0}
          onClick={handleRerunFailed}
        >
          一键重跑失败点{failedPoints !== null ? `（${failedPoints}）` : ''}
        </Button>
        <Button
          loading={resuming}
          disabled={run.status === 'completed' || resumableWithoutFailed === 0}
          onClick={() => handleResumePending(false)}
        >
          继续未完成任务{tasks.length > 0 ? `（${resumableWithoutFailed}）` : ''}
        </Button>
        <Badge
          count={resumableWithoutFailed}
          color="#1677ff"
          style={{ boxShadow: 'none' }}
          title="可续跑未完成任务点"
        />
        <Button
          loading={resumingWithFailed}
          disabled={run.status === 'completed' || resumableWithFailed === 0}
          onClick={() => handleResumePending(true)}
        >
          继续未完成+失败{tasks.length > 0 ? `（${resumableWithFailed}）` : ''}
        </Button>
        <Badge
          count={resumableWithFailed}
          color="#fa8c16"
          style={{ boxShadow: 'none' }}
          title="可续跑总任务点（含失败）"
        />
        <Button icon={<DownloadOutlined />} onClick={handleExport}>导出 Excel</Button>
      </div>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Descriptions size="small" column={4}>
          <Descriptions.Item label="状态"><Tag color={statusInfo.color}>{statusInfo.label}</Tag></Descriptions.Item>
          <Descriptions.Item label="被测手机">{run.phone_serial}</Descriptions.Item>
          <Descriptions.Item label="综测仪">{run.callbox_name}</Descriptions.Item>
          <Descriptions.Item label="测试 ID">{runId?.slice(0, 8)}</Descriptions.Item>
          <Descriptions.Item label="续跑次数">{run.resume_count ?? 0}</Descriptions.Item>
          <Descriptions.Item label="最近续跑时间">
            {run.last_resume_at ? new Date(run.last_resume_at).toLocaleString() : '-'}
          </Descriptions.Item>
          <Descriptions.Item label="最近续跑模式">
            {run.last_resume_include_failed ? '含失败点' : '仅未完成'}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card title="Desense 结果汇总" size="small" style={{ marginBottom: 16 }}>
        <Table dataSource={summary} columns={columns} rowKey={(r) => `${r.technology}-${r.band}-${r.channel_label || 'M'}`} size="small" loading={loading} pagination={false} />
      </Card>

      <Card
        title={`任务矩阵（失败 ${failTaskCount}/${tasks.length}，可续跑未完成 ${resumableWithoutFailed}，可续跑含失败 ${resumableWithFailed}）`}
        size="small"
        style={{ marginBottom: 16 }}
      >
        <Table
          dataSource={tasks}
          columns={taskColumns}
          rowKey={(r) => String(r.id)}
          size="small"
          pagination={{ pageSize: 10 }}
        />
      </Card>

      {sweepData && (
        <Card title={`BLER 扫描曲线: ${selectedLabel}`} size="small">
          <ReactECharts
            style={{ height: 400 }}
            option={{
              xAxis: {
                type: 'category', name: '功率 (dBm)',
                data: sweepData.map((p: any) => p.power_dbm.toFixed(1)),
                nameLocation: 'middle', nameGap: 30,
              },
              yAxis: { type: 'value', name: 'BLER', min: 0, max: 1, nameLocation: 'middle', nameGap: 40 },
              series: [{
                type: 'line', data: sweepData.map((p: any) => p.bler), smooth: true,
                areaStyle: { opacity: 0.3 },
                markLine: { data: [{ yAxis: 0.05, name: '目标 5%', label: { formatter: '目标 5%' }, lineStyle: { color: '#ff4d4f', type: 'dashed' } }] },
              }],
              tooltip: { trigger: 'axis', formatter: (params: any) => `功率: ${params[0].name} dBm<br/>BLER: ${(params[0].value * 100).toFixed(2)}%` },
              grid: { left: 70, right: 30, top: 30, bottom: 50 },
            }}
          />
        </Card>
      )}
    </div>
  );
}
