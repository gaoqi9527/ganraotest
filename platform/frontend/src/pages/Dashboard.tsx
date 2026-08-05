import { useEffect, useState } from 'react';
import { Card, Row, Col, Table, Button, Tag, message } from 'antd';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import api from '../api/client';
import { formatPlatformLocalTime } from '../lib/formatPlatformTime';

const statusMap: Record<string, { color: string; label: string }> = {
  completed: { color: 'green', label: '已完成' },
  running: { color: 'blue', label: '运行中' },
  failed: { color: 'red', label: '失败' },
  cancelled: { color: 'orange', label: '已取消' },
  pending: { color: 'default', label: '等待中' },
};

export default function Dashboard() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<any[]>([]);
  const [devices, setDevices] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [health, setHealth] = useState<{ status: string; version: string; build_marker: string } | null>(null);

  const fetchData = async () => {
    setLoading(true);
    try {
      const [runsRes, devicesRes, instRes] = await Promise.all([
        api.get('/test-runs/'),
        api.get('/devices/'),
        api.get('/instruments/'),
      ]);
      setRuns(runsRes.data);
      setDevices(devicesRes.data);
      setInstruments(instRes.data);
      try {
        const healthRes = await api.get('/health');
        setHealth(healthRes.data);
      } catch {
        setHealth(null);
      }
    } catch {
      message.error('获取数据失败');
    }
    setLoading(false);
  };

  useEffect(() => { fetchData(); }, []);

  const columns = [
    { title: '时间', dataIndex: 'created_at', key: 'time', render: (v: string) => formatPlatformLocalTime(v) },
    { title: '手机', dataIndex: 'phone_serial', key: 'phone' },
    { title: '综测仪', dataIndex: 'callbox_name', key: 'callbox' },
    { title: '状态', dataIndex: 'status', key: 'status', render: (s: string) => {
      const info = statusMap[s] || { color: 'default', label: s };
      return <Tag color={info.color}>{info.label}</Tag>;
    }},
    { title: '操作', key: 'action', render: (_: any, r: any) => (
      <Button type="link" onClick={() => navigate(`/results/${r.id}`)}>查看结果</Button>
    )},
  ];

  const activeCount = runs.filter((r: any) => r.status === 'running').length;
  const todayCount = runs.filter((r: any) => {
    const d = new Date(r.created_at);
    const today = new Date();
    return d && d.toDateString() === today.toDateString();
  }).filter((r: any) => r.status === 'completed').length;

  return (
    <div>
      <h1>Desense 自动化测试平台</h1>
      <div style={{ marginBottom: 12 }}>
        {health ? (
          <Tag color="green">
            后端: {health.status} | v{health.version} | {health.build_marker}
          </Tag>
        ) : (
          <Tag color="red">后端健康检查失败（可能连接到旧服务或后端未启动）</Tag>
        )}
      </div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card title="运行中" size="small" style={{ textAlign: 'center' }}>
            <div style={{ fontSize: 32, fontWeight: 'bold', color: '#1677ff' }}>{activeCount}</div>
          </Card>
        </Col>
        <Col span={6}>
          <Card title="今日完成" size="small" style={{ textAlign: 'center' }}>
            <div style={{ fontSize: 32, fontWeight: 'bold', color: '#52c41a' }}>{todayCount}</div>
          </Card>
        </Col>
        <Col span={6}>
          <Card title="仪表状态" size="small">
            {instruments.length === 0 ? '未配置' : instruments.map((i: any) => (
              <Tag key={i.name} color={i.online ? 'green' : 'red'}>{i.name}: {i.online ? '在线' : '离线'}</Tag>
            ))}
          </Card>
        </Col>
        <Col span={6}>
          <Card title="手机连接" size="small">
            {devices.length > 0 ? devices.map((d: any) => (
              <Tag key={d.serial} color="blue">{d.serial} ({d.model || '未知'})</Tag>
            )) : <span style={{ color: '#999' }}>未连接设备</span>}
          </Card>
        </Col>
      </Row>

      <Card title="测试记录" extra={
        <span>
          <Button icon={<ReloadOutlined />} onClick={fetchData} style={{ marginRight: 8 }}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/config')}>新建测试</Button>
        </span>
      }>
        <Table dataSource={runs} columns={columns} rowKey="id" size="small" loading={loading} />
      </Card>
    </div>
  );
}
