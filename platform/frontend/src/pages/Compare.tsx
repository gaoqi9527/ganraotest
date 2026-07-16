import { useEffect, useState } from 'react';
import { Card, Select, Button, Table, Tag, Space, message } from 'antd';
import { SwapOutlined } from '@ant-design/icons';
import api from '../api/client';

export default function Compare() {
  const [runs, setRuns] = useState<any[]>([]);
  const [runA, setRunA] = useState<string | null>(null);
  const [runB, setRunB] = useState<string | null>(null);
  const [summaryA, setSummaryA] = useState<any[]>([]);
  const [summaryB, setSummaryB] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api.get('/test-runs/').then(r => setRuns(r.data));
  }, []);

  const loadComparison = async () => {
    if (!runA || !runB) { message.warning('请选择两次测试进行对比'); return; }
    setLoading(true);
    try {
      const [a, b] = await Promise.all([
        api.get(`/results/run/${runA}/summary`),
        api.get(`/results/run/${runB}/summary`),
      ]);
      setSummaryA(a.data);
      setSummaryB(b.data);
    } catch {
      message.error('加载对比数据失败');
    }
    setLoading(false);
  };

  const compareData: any[] = [];
  for (const item of summaryA) {
    for (const [scenario, data] of Object.entries<any>(item.scenarios)) {
      const matchB = summaryB.find((s: any) => s.technology === item.technology && s.band === item.band);
      const dataB = matchB?.scenarios?.[scenario];
      const delta = dataB && data.desense_db !== undefined && dataB.desense_db !== undefined
        ? (dataB.desense_db - data.desense_db).toFixed(2)
        : '-';
      compareData.push({
        key: `${item.technology}-${item.band}-${scenario}`,
        technology: item.technology,
        band: item.band,
        scenario,
        desenseA: data.desense_db?.toFixed(2) || '-',
        desenseB: dataB?.desense_db?.toFixed(2) || '-',
        delta,
      });
    }
  }

  const columns = [
    { title: '制式', dataIndex: 'technology', width: 60 },
    { title: '频段', dataIndex: 'band', width: 60 },
    { title: '场景', dataIndex: 'scenario' },
    { title: '测试 A Desense (dB)', dataIndex: 'desenseA', render: (v: string) => v !== '-' ? <Tag color={parseFloat(v) > -1 ? 'green' : 'red'}>{v}</Tag> : '-' },
    { title: '测试 B Desense (dB)', dataIndex: 'desenseB', render: (v: string) => v !== '-' ? <Tag color={parseFloat(v) > -1 ? 'green' : 'red'}>{v}</Tag> : '-' },
    { title: '差值 (dB)', dataIndex: 'delta', render: (v: string) => {
      if (v === '-') return '-';
      const n = parseFloat(v);
      return <Tag color={Math.abs(n) < 1 ? 'green' : Math.abs(n) < 3 ? 'orange' : 'red'}>{v}</Tag>;
    }},
  ];

  const completedRuns = runs.filter(r => r.status === 'completed');

  return (
    <div>
      <h1><SwapOutlined /> 测试结果对比</h1>
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space style={{ width: '100%' }}>
          <Select
            style={{ width: 380 }}
            placeholder="选择测试 A"
            value={runA}
            onChange={setRunA}
            options={completedRuns.map(r => ({ value: r.id, label: `${r.id.slice(0, 8)} - ${r.phone_serial}` }))}
          />
          <SwapOutlined style={{ color: '#1677ff', fontSize: 18 }} />
          <Select
            style={{ width: 380 }}
            placeholder="选择测试 B"
            value={runB}
            onChange={setRunB}
            options={completedRuns.map(r => ({ value: r.id, label: `${r.id.slice(0, 8)} - ${r.phone_serial}` }))}
          />
          <Button type="primary" onClick={loadComparison} loading={loading}>开始对比</Button>
        </Space>
      </Card>

      {compareData.length > 0 && (
        <Card title="对比结果" size="small">
          <Table dataSource={compareData} columns={columns} size="small" pagination={false} />
        </Card>
      )}

      {compareData.length === 0 && !loading && runA && runB && (
        <Card size="small"><p style={{ textAlign: 'center', color: '#999' }}>两次测试的频段或场景不匹配，无法对比</p></Card>
      )}
    </div>
  );
}
