import { useState, useMemo } from 'react';
import { Outlet, useNavigate, useLocation } from 'react-router-dom';
import { Layout, Menu, message } from 'antd';
import {
  SettingOutlined,
} from '@ant-design/icons';
import { isConfigTestPath, useConfigTestLock } from '../../context/ConfigTestLockContext';
import { hideCmw500Config } from '../../lib/featureFlags';

const { Sider, Content, Footer } = Layout;

const baseMenuItems = [
  { key: '/config', icon: <SettingOutlined />, label: '测试配置 MT8821C' },
  ...(hideCmw500Config
    ? []
    : [{ key: '/config-cmw500', icon: <SettingOutlined />, label: '测试配置 CMW500' }]),
];

export default function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);
  const { lock } = useConfigTestLock();

  const isFullPage = location.pathname.startsWith('/monitor') || location.pathname.startsWith('/results');

  const menuItems = useMemo(
    () => baseMenuItems.map((item) => ({
      ...item,
      disabled: lock.active
        && isConfigTestPath(item.key)
        && item.key !== lock.source,
    })),
    [lock.active, lock.source],
  );

  const handleMenuClick = ({ key }: { key: string }) => {
    if (
      lock.active
      && isConfigTestPath(key)
      && key !== lock.source
    ) {
      message.warning('测试进行中，请勿切换测试配置页面');
      return;
    }
    navigate(key);
  };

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
            onClick={handleMenuClick}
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
