import { Navigate, Routes, Route } from 'react-router-dom';
import AppLayout from './components/layout/AppLayout';
import TestConfig from './pages/TestConfig';
import TestConfigCmw500 from './pages/TestConfigCmw500';
import LiveMonitor from './pages/LiveMonitor';
import ResultsViewer from './pages/ResultsViewer';
import Compare from './pages/Compare';
import LabWorkbench from './pages/LabWorkbench';
import LabInstrumentStatus from './pages/LabInstrumentStatus';
import SensitivityWorkbench from './pages/SensitivityWorkbench';
import { ConfigTestLockProvider } from './context/ConfigTestLockContext';
import { hideCmw500Config } from './lib/featureFlags';

export default function App() {
  return (
    <ConfigTestLockProvider>
      <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Navigate to="/config" replace />} />
        <Route path="/config" element={<TestConfig />} />
        {!hideCmw500Config && (
          <Route path="/config-cmw500" element={<TestConfigCmw500 />} />
        )}
        {hideCmw500Config && (
          <Route path="/config-cmw500" element={<Navigate to="/config" replace />} />
        )}
        <Route path="/monitor/:runId" element={<LiveMonitor />} />
        <Route path="/results/:runId" element={<ResultsViewer />} />
        <Route path="/compare" element={<Compare />} />
        <Route path="/lab" element={<LabWorkbench />} />
        <Route path="/lab/status" element={<LabInstrumentStatus />} />
        <Route path="/lab/sensitivity" element={<SensitivityWorkbench />} />
      </Route>
    </Routes>
    </ConfigTestLockProvider>
  );
}
