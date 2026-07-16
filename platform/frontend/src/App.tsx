import { Routes, Route } from 'react-router-dom';
import AppLayout from './components/layout/AppLayout';
import Dashboard from './pages/Dashboard';
import TestConfig from './pages/TestConfig';
import LiveMonitor from './pages/LiveMonitor';
import ResultsViewer from './pages/ResultsViewer';
import Compare from './pages/Compare';
import LabWorkbench from './pages/LabWorkbench';
import LabInstrumentStatus from './pages/LabInstrumentStatus';
import SensitivityWorkbench from './pages/SensitivityWorkbench';

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/config" element={<TestConfig />} />
        <Route path="/monitor/:runId" element={<LiveMonitor />} />
        <Route path="/results/:runId" element={<ResultsViewer />} />
        <Route path="/compare" element={<Compare />} />
        <Route path="/lab" element={<LabWorkbench />} />
        <Route path="/lab/status" element={<LabInstrumentStatus />} />
        <Route path="/lab/sensitivity" element={<SensitivityWorkbench />} />
      </Route>
    </Routes>
  );
}
