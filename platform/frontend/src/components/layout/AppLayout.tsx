import { useState } from 'react';
import { Outlet, useNavigate, useLocation } from 'react-router-dom';
import { Layout, Menu } from 'antd';
import {
  SettingOutlined,
} from '@ant-design/icons';

const { Sider, Content, Footer } = Layout;

const menuItems = [
  { key: '/config', icon: <SettingOutlined />, label: '测试配置 MT8821C' },
  { key: '/config-cmw500', icon: <SettingOutlined />, label: '测试配置 CMW500' },
];

export default function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  const isFullPage = location.pathname.startsWith('/monitor') || location.pathname.startsWith('/results');

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {!isFullPage && (
        <Sider
          collapsible
          collapsed={collapsed}
          onCollapse={setCollapsed}
          theme="dark"
        >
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
            style={{ borderRight: 0 }}
          />
        </Sider>
      )}
      <Layout>
        <Content style={{ margin: 16, minHeight: 280 }}>
          <Outlet />
        </Content>
        {!isFullPage && (
          <Footer
            style={{
              padding: '12px 16px',
              textAlign: 'center',
              color: 'rgba(0,0,0,0.45)',
              fontSize: 12,
              background: 'transparent',
            }}
          >
            Design & Interpretation：Gavin（EMC）
          </Footer>
        )}
      </Layout>
    </Layout>
  );
}
