import { useState } from 'react';
import { Outlet, useNavigate, useLocation } from 'react-router-dom';
import { Layout, Menu } from 'antd';
import {
  DashboardOutlined,
  SettingOutlined,
  SwapOutlined,
  ExperimentOutlined,
  RadarChartOutlined,
  DotChartOutlined,
} from '@ant-design/icons';

const { Sider, Content } = Layout;

const menuItems = [
  { key: '/', icon: <DashboardOutlined />, label: '仪表盘' },
  { key: '/config', icon: <SettingOutlined />, label: '测试配置' },
  { key: '/lab', icon: <ExperimentOutlined />, label: '实验室调试' },
  { key: '/lab/status', icon: <RadarChartOutlined />, label: '仪表状态' },
  { key: '/lab/sensitivity', icon: <DotChartOutlined />, label: '灵敏度判读' },
  { key: '/compare', icon: <SwapOutlined />, label: '结果对比' },
];

export default function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  const isFullPage = location.pathname.startsWith('/monitor') || location.pathname.startsWith('/results');

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {!isFullPage && (
        <Sider collapsible collapsed={collapsed} onCollapse={setCollapsed} theme="dark">
          <div style={{
            height: 48, margin: 16,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            color: '#fff', fontWeight: 'bold', fontSize: collapsed ? 14 : 18,
            whiteSpace: 'nowrap', overflow: 'hidden',
          }}>
            {collapsed ? 'DT' : 'Desense 测试平台'}
          </div>
          <Menu
            theme="dark"
            mode="inline"
            selectedKeys={[location.pathname]}
            items={menuItems}
            onClick={({ key }) => navigate(key)}
          />
        </Sider>
      )}
      <Layout>
        <Content style={{ margin: 16, minHeight: 280 }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
