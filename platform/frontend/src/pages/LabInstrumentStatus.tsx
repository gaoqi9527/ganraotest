import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Input,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import { ApiOutlined, ReloadOutlined } from '@ant-design/icons';
import api from '../api/client';

const { Text, Paragraph } = Typography;

interface QueryRow {
  command: string;
  response: string;
  ok: boolean;
  parsed_code?: number | null;
  registered?: boolean;
  reference?: string;
  matches_reference?: boolean;
}

interface SnapshotData {
  instrument_id: string;
  connected: boolean;
  callstat_code: number | null;
  instrument_registered: boolean;
  registration_codes: number[];
  queries: QueryRow[];
  phone: {
    available: boolean;
    registered?: boolean;
    operator?: string;
    earfcn?: string | null;
    error?: string;
  };
  reference: {
    instrument_queries: Record<string, string>;
    phone_side: Record<string, unknown>;
    note?: string;
  };
  summary: string;
}

const CALLSTAT_HINT: Record<number, string> = {
  1: '空闲',
  2: '已驻网（文档）',
  6: '已驻网（本台实测）',
};

export default function LabInstrumentStatus() {
  const [instruments, setInstruments] = useState<any[]>([]);
  const [instrumentId, setInstrumentId] = useState('mt8821_lte');
  const [phoneSerial, setPhoneSerial] = useState('00360365F000034');
  const [loading, setLoading] = useState(false);
  const [snapshot, setSnapshot] = useState<SnapshotData | null>(null);

  useEffect(() => {
    api.get('/instruments').then((r) => setInstruments(r.data || []));
  }, []);

  const readSnapshot = useCallback(async () => {
    setLoading(true);
    try {
      const params = phoneSerial.trim() ? { phone_serial: phoneSerial.trim() } : {};
      const { data } = await api.get(`/lab/${instrumentId}/snapshot`, { params, timeout: 60000 });
      setSnapshot(data);
      message.success('仪表状态已读取');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e.message || '读取失败');
      setSnapshot(null);
    } finally {
      setLoading(false);
    }
  }, [instrumentId, phoneSerial]);

  const columns = [
    {
      title: 'SCPI',
      dataIndex: 'command',
      width: 160,
      render: (v: string) => <Text code>{v}</Text>,
    },
    {
      title: '返回',
      dataIndex: 'response',
      render: (v: string, row: QueryRow) => (
        <Space>
          <Text>{v}</Text>
          {row.command === 'CALLSTAT?' && row.parsed_code != null && (
            <Tag color={row.registered ? 'success' : 'default'}>
              {row.parsed_code}
              {CALLSTAT_HINT[row.parsed_code] ? ` ${CALLSTAT_HINT[row.parsed_code]}` : ''}
            </Tag>
          )}
        </Space>
      ),
    },
    {
      title: '参考快照',
      dataIndex: 'reference',
      width: 120,
      render: (v: string | undefined, row: QueryRow) => {
        if (v == null) return <Text type="secondary">—</Text>;
        if (row.matches_reference) return <Tag color="blue">{v}</Tag>;
        return <Tag>{v}</Tag>;
      },
    },
    {
      title: '状态',
      dataIndex: 'ok',
      width: 72,
      render: (ok: boolean) => (ok ? <Tag color="success">OK</Tag> : <Tag color="error">ERR</Tag>),
    },
  ];

  return (
    <div>
      <Typography.Title level={3}>仪表状态读取</Typography.Title>
      <Paragraph type="secondary">
        一键查询 CALLSTAT / BAND / 信道 / SIM 等；可与实验室注网成功快照对照。驻网判定码：
        {snapshot?.registration_codes?.join(', ') ?? '2, 6'}
      </Paragraph>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Row gutter={16} align="middle">
          <Col>
            <Space>
              <Text>仪表</Text>
              <Select
                style={{ width: 200 }}
                value={instrumentId}
                onChange={setInstrumentId}
                options={instruments.map((i) => ({
                  label: i.name || i.id,
                  value: i.id || i.name,
                }))}
              />
            </Space>
          </Col>
          <Col>
            <Space>
              <Text>手机序列号</Text>
              <Input
                style={{ width: 220 }}
                value={phoneSerial}
                onChange={(e) => setPhoneSerial(e.target.value)}
                placeholder="留空则仅查仪表"
              />
            </Space>
          </Col>
          <Col>
            <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={loading}
              onClick={readSnapshot}
            >
              读取当前状态
            </Button>
          </Col>
        </Row>
      </Card>

      {snapshot?.reference?.note && (
        <Alert type="info" showIcon message={snapshot.reference.note} style={{ marginBottom: 16 }} />
      )}

      {snapshot && (
        <>
          <Card title="综合判定" size="small" style={{ marginBottom: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Alert
                type={snapshot.instrument_registered ? 'success' : 'warning'}
                showIcon
                message={snapshot.summary}
              />
              <Descriptions size="small" column={3} bordered>
                <Descriptions.Item label="CALLSTAT">
                  {snapshot.callstat_code ?? '—'}
                  {snapshot.callstat_code != null && CALLSTAT_HINT[snapshot.callstat_code] && (
                    <Text type="secondary"> ({CALLSTAT_HINT[snapshot.callstat_code]})</Text>
                  )}
                </Descriptions.Item>
                <Descriptions.Item label="仪表驻网">
                  {snapshot.instrument_registered ? (
                    <Tag color="success">是</Tag>
                  ) : (
                    <Tag>否</Tag>
                  )}
                </Descriptions.Item>
                <Descriptions.Item label="手机驻网">
                  {!snapshot.phone.available ? (
                    <Text type="secondary">未查询</Text>
                  ) : snapshot.phone.error ? (
                    <Tag color="error">失败</Tag>
                  ) : snapshot.phone.registered ? (
                    <Tag color="success">是</Tag>
                  ) : (
                    <Tag>否</Tag>
                  )}
                </Descriptions.Item>
                {snapshot.phone.available && !snapshot.phone.error && (
                  <>
                    <Descriptions.Item label="运营商">{snapshot.phone.operator || '—'}</Descriptions.Item>
                    <Descriptions.Item label="EARFCN">{snapshot.phone.earfcn ?? '—'}</Descriptions.Item>
                  </>
                )}
              </Descriptions>
            </Space>
          </Card>

          <Card title="SCPI 查询结果" size="small">
            <Table
              size="small"
              pagination={false}
              dataSource={snapshot.queries.map((q, i) => ({ ...q, key: i }))}
              columns={columns}
            />
          </Card>
        </>
      )}

      {!snapshot && !loading && (
        <Card>
          <Space direction="vertical" align="center" style={{ width: '100%', padding: 32 }}>
            <ApiOutlined style={{ fontSize: 48, color: '#999' }} />
            <Text type="secondary">点击「读取当前状态」连接仪表并批量查询</Text>
          </Space>
        </Card>
      )}
    </div>
  );
}
