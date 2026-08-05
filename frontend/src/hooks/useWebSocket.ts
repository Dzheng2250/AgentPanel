import { useEffect } from 'react';
import { wsClient } from '../lib/ws';
import { useTaskStore } from '../stores/useTaskStore';
import type { Message, TaskStatus, WorkItem } from '../types';

export function useWebSocket() {
  const applyMessage = useTaskStore(s => s.applyMessage);
  const applyStatus = useTaskStore(s => s.applyWorkItemStatus);
  const applyTaskStatus = useTaskStore(s => s.applyTaskStatus);
  const currentTaskId = useTaskStore(s => s.current?.task.id);
  const fetchOne = useTaskStore(s => s.fetchOne);

  useEffect(() => {
    wsClient.start();
    const unsub = wsClient.onMessage((msg: any) => {
      switch (msg.type) {
        case 'ws_connected':
          if (currentTaskId) void fetchOne(currentTaskId);
          break;
        case 'message_created':
          applyMessage(msg.message as Message);
          break;
        case 'work_item_status':
          applyStatus(msg.work_item_id, msg.status as WorkItem['status']);
          break;
        case 'task_status':
          applyTaskStatus(msg.task_id, msg.status as TaskStatus);
          break;
        case 'commit_created':
          // 简化：刷新整个 task view
          if (msg.work_item_id) {
            // could re-fetch
          }
          break;
        case 'control_plane_updated':
          window.dispatchEvent(new CustomEvent('control-plane-updated', { detail: msg }));
          if (msg.task_id && msg.task_id === currentTaskId) {
            void fetchOne(msg.task_id);
          }
          break;
        case 'writer_changed':
          // 后面 AgentCard 监听
          break;
      }
    });
    return () => {
      unsub();
      // 不要 stop，单例
    };
  }, [applyMessage, applyStatus, applyTaskStatus, currentTaskId, fetchOne]);
}