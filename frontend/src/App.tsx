import { Routes, Route, Navigate } from 'react-router-dom';
import { Dashboard } from './pages/Dashboard';
import { TaskDetail } from './pages/TaskDetail';
import { GroupManager } from './pages/GroupManager';
import { Sidebar } from './components/layout/Sidebar';
import { ToastHost } from './components/ui/ToastHost';
import { ConfirmHost } from './components/ui/ConfirmHost';

export default function App() {
  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar />
      <main className="flex-1 overflow-auto">
        <Routes>
          <Route path="/" element={<Navigate to="/tasks" replace />} />
          <Route path="/tasks" element={<Dashboard />} />
          <Route path="/tasks/:taskId" element={<TaskDetail />} />
          <Route path="/groups" element={<GroupManager />} />
        </Routes>
      </main>
      <ToastHost />
      <ConfirmHost />
    </div>
  );
}
