import { useParams, useNavigate } from 'react-router-dom';
import { Button, Card, Progress, Tag, Descriptions, Alert, List, Typography } from 'antd';
import { StopOutlined, ArrowLeftOutlined } from '@ant-design/icons';
import { useEffect, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import { useSSE } from '../hooks/useSSE';
import api from '../api/client';

export default function LiveMonitor() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const { latest, events } = useSSE(runId || null);
  const [run, setRun] = useState<any>({});
  const [sweepPoints, setSweepPoints] = useState<{ power: number; bler: number }[]>([]);

  useEffect(() => {
    if (runId) {
      api.get(`/test-runs/${runId}`).then(r => setRun(r.data));
    }
  }, [runId]);

  // Accumulate sweep points when new measurement data arrives
  useEffect(() => {
    if (latest?.power_dbm !== undefined && latest?.bler !== undefined) {
      setSweepPoints(prev => {
        const exists = prev.find(p => Math.abs(p.power - (latest.power_dbm || 0)) < 0.1);
        if (exists) return prev.map(p => p.power === exists.power ? { power: p.power, bler: latest.bler! } : p);
        return [...prev, { power: latest.power_dbm!, bler: latest.bler! }].sort((a, b) => b.power - a.power);
      });
    }
  }, [latest]);

  const handleStop = async () => {
    await api.post(`/test-runs/${runId}/stop`);
    navigate(`/results/${runId}`);
  };

  const progress = latest?.progress_pct || 0;
  const isRunning = latest?.state !== 'completed' && latest?.state !== 'error';
  const stateMap: Record<string, { color: string; label: string }> = {
    initializing: { color: 'processing', label: '初始化中' },
    configuring: { color: 'processing', label: '配置频段' },
    attach_retry: { color: 'orange', label: '重试注册' },
    measuring: { color: 'blue', label: '测量中' },
    measuring_progress: { color: 'blue', label: '扫描中' },
    recovery: { color: 'magenta', label: '恢复执行' },
    progress: { color: 'cyan', label: '进行中' },
    completed: { color: 'green', label: '已完成' },
    error: { color: 'red', label: '出错' },
  };
  const stateInfo = stateMap[latest?.state || ''] || { color: 'default', label: latest?.state || '等待中' };
  const recoveryEvents = events.filter((e) => e.state === 'recovery').slice(-8).reverse();

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 16 }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/')}>返回</Button>
        <h2 style={{ margin: 0 }}>实时监控 - {runId?.slice(0, 8)}</h2>
        {isRunning && (
          <Button danger icon={<StopOutlined />} onClick={handleStop}>停止测试</Button>
        )}
        <Button onClick={() => navigate(`/results/${runId}`)}>查看完整结果</Button>
      </div>

      {latest?.state === 'error' && (
        <Alert type="error" message={`测试失败: ${latest.message}`} style={{ marginBottom: 16 }} closable />
      )}

      <Card size="small" style={{ marginBottom: 16 }}>
        <Descriptions size="small" column={4}>
          <Descriptions.Item label="状态"><Tag color={stateInfo.color}>{stateInfo.label}</Tag></Descriptions.Item>
          <Descriptions.Item label="当前频段">{latest?.band || '-'}</Descriptions.Item>
          <Descriptions.Item label="当前场景">{latest?.scenario || '-'}</Descriptions.Item>
          <Descriptions.Item label="进度">{latest?.message || '-'}</Descriptions.Item>
        </Descriptions>
        <Progress
          percent={progress}
          status={latest?.state === 'error' ? 'exception' : progress >= 100 ? 'success' : 'active'}
          format={() => `${progress.toFixed(1)}%`}
        />
      </Card>

      {sweepPoints.length > 0 && (
        <Card title="实时 BLER 扫描曲线" size="small">
          <ReactECharts
            style={{ height: 400 }}
            option={{
              xAxis: {
                type: 'category',
                name: '功率 (dBm)',
                data: sweepPoints.map(p => p.power.toFixed(1)),
                nameLocation: 'middle',
                nameGap: 30,
              },
              yAxis: { type: 'value', name: 'BLER', min: 0, max: 1, nameLocation: 'middle', nameGap: 40 },
              series: [{
                type: 'line',
                data: sweepPoints.map(p => p.bler),
                smooth: true,
                areaStyle: { opacity: 0.3 },
                markLine: { data: [{ yAxis: 0.05, name: '目标 5%', label: { formatter: '目标 5%' }, lineStyle: { color: '#ff4d4f', type: 'dashed' } }] },
              }],
              tooltip: { trigger: 'axis', formatter: (params: any) => `功率: ${params[0].name} dBm<br/>BLER: ${(params[0].value * 100).toFixed(2)}%` },
              grid: { left: 70, right: 30, top: 30, bottom: 50 },
            }}
          />
        </Card>
      )}

      <Card title="Recovery 轨迹" size="small" style={{ marginTop: 16 }}>
        {recoveryEvents.length === 0 ? (
          <Typography.Text type="secondary">当前运行未触发恢复动作</Typography.Text>
        ) : (
          <List
            size="small"
            dataSource={recoveryEvents}
            renderItem={(evt) => (
              <List.Item>
                <div style={{ width: '100%' }}>
                  <div>
                    <Tag color="magenta">Recovery</Tag>
                    <Tag>{evt.band || '-'}</Tag>
                    <Tag>{evt.scenario || '-'}</Tag>
                    {evt.iteration !== undefined && <Tag>iter {evt.iteration}</Tag>}
                    {evt.retry_index !== undefined && <Tag>retry {evt.retry_index}</Tag>}
                  </div>
                  <Typography.Text>{evt.message}</Typography.Text>
                </div>
              </List.Item>
            )}
          />
        )}
      </Card>
    </div>
  );
}
