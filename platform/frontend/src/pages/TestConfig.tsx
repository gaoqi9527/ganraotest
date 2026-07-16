import { useEffect, useState } from 'react';
import { Card, Form, Input, Select, Button, message, Space, Tabs, Checkbox, Row, Col, InputNumber, Radio, Tooltip } from 'antd';
import { PlayCircleOutlined, SaveOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { dump as yamlDump } from 'js-yaml';
import api from '../api/client';

const ALL_LTE_BANDS = ['B1','B2','B3','B4','B5','B7','B8','B12','B13','B17','B20','B25','B26','B28','B66','B38','B40','B41'];
const ALL_NR_BANDS = ['N1','N2','N3','N5','N7','N8','N12','N20','N25','N26','N28','N66','N38','N40','N41','N77','N78','N79'];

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
  const [selectedLte, setSelectedLte] = useState<string[]>(['B3','B7','B41']);
  const [selectedNr, setSelectedNr] = useState<string[]>(['N78']);
  const [starting, setStarting] = useState(false);
  const [quickStarting, setQuickStarting] = useState(false);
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

  const buildYaml = (values: any) => {
    const techs = [];
    if (techMode === 'LTE' && selectedLte.length) techs.push({ name: 'LTE', bands: selectedLte });
    if (techMode === 'NR' && selectedNr.length) techs.push({ name: 'NR', bands: selectedNr });
    if (techMode === 'WIFI') techs.push({ name: 'WIFI', bands: ['WIFI_2G', 'WIFI_5G'] });
    const scenarios = [];
    if (values.include_reference) {
      scenarios.push({
        name: 'reference', display_name: '基准态（熄屏）', reference: true,
        phone_state: { screen: 'off', camera: 'off', charging: false, usb_data: false },
      });
    }
    if (values.include_screen_on) {
      scenarios.push({
        name: 'screen_on_bright', display_name: '亮屏-最大亮度',
        phone_state: { screen: 'on', brightness: 100, camera: 'off', charging: false, usb_data: false },
      });
    }
    if (values.include_camera_preview) {
      scenarios.push({
        name: 'camera_preview', display_name: '相机预览',
        phone_state: { screen: 'on', brightness: 50, camera: 'preview', charging: false, usb_data: false },
      });
    }
    if (values.include_camera_recording) {
      scenarios.push({
        name: 'camera_recording', display_name: '相机录像',
        phone_state: { screen: 'on', camera: 'recording', charging: false, usb_data: false },
      });
    }
    if (values.include_vibration) {
      scenarios.push({
        name: 'vibration', display_name: '马达振动（灭屏）',
        phone_state: { emc_module: 'vibrator', screen: 'off', camera: 'off', charging: false, usb_data: false },
      });
    }
    if (values.include_glyph_on) {
      scenarios.push({
        name: 'glyph_on', display_name: '灯带常亮（灭屏）',
        phone_state: { emc_module: 'glyph_torch', screen: 'off', camera: 'off', charging: false, usb_data: false },
      });
    }
    if (values.include_usb_charging) {
      scenarios.push({
        name: 'usb_charging', display_name: 'USB 充电',
        phone_state: { screen: 'off', camera: 'off', charging: true, usb_data: false },
      });
    }
    if (values.include_usb_data) {
      scenarios.push({
        name: 'usb_data', display_name: 'USB 数据传输',
        phone_state: { screen: 'off', camera: 'off', charging: true, usb_data: true },
      });
    }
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
      if (techMode === 'LTE' && !selectedLte.length) {
        message.error('请至少选择一个 LTE 频段');
        setStarting(false);
        return;
      }
      if (techMode === 'NR' && !selectedNr.length) {
        message.error('请至少选择一个 NR 频段');
        setStarting(false);
        return;
      }
      const yamlObj = buildYaml(values);
      const yamlStr = toYaml(yamlObj);

      const planRes = await api.post('/test-plans/', {
        project_id: values.project_id,
        name: values.plan_name || '快速测试',
        description: values.plan_description || '',
        yaml_config: yamlStr,
      });

      const runRes = await api.post('/test-runs/', {
        project_id: values.project_id,
        test_plan_id: planRes.data.id,
        phone_serial: values.phone_serial,
        phone_model: values.phone_model || '',
        callbox_name: values.callbox_name,
        notes: values.notes || '',
      });

      await api.post(`/test-runs/${runRes.data.id}/start`);
      navigate(`/monitor/${runRes.data.id}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '启动测试失败');
      setStarting(false);
    }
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

  return (
    <div>
      <h1>测试配置</h1>
      <Form form={form} layout="vertical" initialValues={{
        plan_name: '全频段 Desense 扫描',
        project_id: projects[0]?.id,
        callbox_name: instruments[0]?.name,
        phone_serial: devices[0]?.serial,
        target_bler: 0.05, stab_delay: 3, iterations: 3,
        recovery_profile: 'default',
        power_start: -80, power_stop: -110, power_step: 1, subframes: 200,
        include_reference: true, include_screen_on: true,
        include_camera_preview: true, include_camera_recording: true,
        include_vibration: true, include_glyph_on: true,
        include_usb_charging: true, include_usb_data: true,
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

        <Card title="测试场景" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={8}><Form.Item name="include_reference" valuePropName="checked"><Checkbox>基准态（熄屏、无充电、无 USB）</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_screen_on" valuePropName="checked"><Checkbox>亮屏 - 最大亮度</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_camera_preview" valuePropName="checked"><Checkbox>相机预览模式</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_camera_recording" valuePropName="checked"><Checkbox>相机录像模式</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_vibration" valuePropName="checked"><Checkbox>马达振动（强制灭屏）</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_glyph_on" valuePropName="checked"><Checkbox>灯带常亮（强制灭屏）</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_usb_charging" valuePropName="checked"><Checkbox>USB 充电</Checkbox></Form.Item></Col>
            <Col span={8}><Form.Item name="include_usb_data" valuePropName="checked"><Checkbox>USB 数据传输</Checkbox></Form.Item></Col>
          </Row>
        </Card>

        <Card title="灵敏度测试参数" size="small" style={{ marginBottom: 16 }}>
          <Row gutter={16}>
            <Col span={4}><Form.Item name="target_bler" label="目标 BLER"><InputNumber min={0.01} max={0.20} step={0.01} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="stab_delay" label="稳定时间 (秒)"><InputNumber min={0.5} max={10} step={0.5} style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={4}><Form.Item name="iterations" label="迭代次数"><InputNumber min={1} max={10} style={{ width: '100%' }} /></Form.Item></Col>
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
          <Button size="large" icon={<SaveOutlined />}>保存计划</Button>
        </Space>
      </Form>
    </div>
  );
}
