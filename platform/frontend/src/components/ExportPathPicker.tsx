import { useCallback, useEffect, useState, type CSSProperties } from 'react';
import { Button, Input, Space, Typography, message } from 'antd';
import { FolderOpenOutlined } from '@ant-design/icons';
import api from '../api/client';

type ExportPathPickerProps = {
  style?: CSSProperties;
};

export default function ExportPathPicker({ style }: ExportPathPickerProps) {
  const [exportPath, setExportPath] = useState('');
  const [loading, setLoading] = useState(false);
  const [browsing, setBrowsing] = useState(false);

  const refreshExportPath = useCallback(async () => {
    setLoading(true);
    try {
      const response = await api.get('/settings/export-dir');
      setExportPath(String(response.data.path || ''));
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '读取 Excel 保存路径失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshExportPath();
  }, [refreshExportPath]);

  const handleBrowse = async () => {
    setBrowsing(true);
    try {
      const response = await api.post('/settings/export-dir/browse');
      const nextPath = String(response.data.path || '');
      setExportPath(nextPath);
      if (response.data.selected) {
        message.success(`Excel 将自动保存到：${nextPath}`);
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '打开文件夹选择窗口失败');
    } finally {
      setBrowsing(false);
    }
  };

  const handleApplyPath = async () => {
    const trimmed = exportPath.trim();
    if (!trimmed) {
      message.warning('请先选择或输入保存文件夹');
      return;
    }
    setLoading(true);
    try {
      const response = await api.put('/settings/export-dir', { path: trimmed });
      const saved = String(response.data.path || trimmed);
      setExportPath(saved);
      message.success(`Excel 将自动保存到：${saved}`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '保存路径无效');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={style}>
      <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>
        测试结束后，灵敏度 Excel 将自动保存到下方目录（MT8821C / CMW500 共用）
      </Typography.Text>
      <Space.Compact style={{ width: '100%', maxWidth: 960 }}>
        <Input
          value={exportPath}
          onChange={(event) => setExportPath(event.target.value)}
          placeholder="请选择 Excel 自动保存文件夹"
          disabled={loading || browsing}
          onPressEnter={() => { void handleApplyPath(); }}
        />
        <Button icon={<FolderOpenOutlined />} onClick={() => { void handleBrowse(); }} loading={browsing}>
          选择文件夹
        </Button>
        <Button onClick={() => { void handleApplyPath(); }} loading={loading} disabled={browsing}>
          应用
        </Button>
      </Space.Compact>
    </div>
  );
}
