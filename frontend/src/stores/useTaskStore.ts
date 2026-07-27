import { create } from 'zustand';
import type { Task, TaskStatus, WorkItem, Message } from '../types';
import { api } from '../lib/api';

interface TaskState {
  tasks: Task[];
  current: { task: Task; work_items: WorkItem[]; messages: Message[] } | null;
  loading: boolean;
  error: string | null;

  fetchAll: () => Promise<void>;
  fetchOne: (id: string) => Promise<void>;
  create: (body: Parameters<typeof api.createTask>[0]) => Promise<Task>;
  abort: (id: string) => Promise<void>;
  remove: (id: string) => Promise<void>;

  // WS-driven updates
  applyMessage: (msg: Message) => void;
  applyWorkItemStatus: (workItemId: string, status: WorkItem['status']) => void;
  applyTaskStatus: (taskId: string, status: TaskStatus) => void;
}

export const useTaskStore = create<TaskState>((set, get) => ({
  tasks: [],
  current: null,
  loading: false,
  error: null,

  fetchAll: async () => {
    set({ loading: true, error: null });
    try {
      const tasks = await api.listTasks();
      set({ tasks, loading: false });
    } catch (e: any) {
      set({ error: e.message, loading: false });
    }
  },

  fetchOne: async (id) => {
    set({ loading: true, error: null });
    try {
      const data = await api.getTaskFull(id);
      set({ current: data, loading: false });
    } catch (e: any) {
      set({ error: e.message, loading: false });
    }
  },

  create: async (body) => {
    const task = await api.createTask(body);
    set({ tasks: [task, ...get().tasks] });
    return task;
  },

  abort: async (id) => {
    await api.abortTask(id);
    await get().fetchAll();
  },

  remove: async (id) => {
    await api.deleteTask(id);
    set({ tasks: get().tasks.filter(t => t.id !== id) });
  },

  applyMessage: (msg) => {
    const cur = get().current;
    if (cur && (msg.task_id === cur.task.id || msg.work_item_id)) {
      // de-dup
      if (cur.messages.find(m => m.id === msg.id)) return;
      set({ current: { ...cur, messages: [...cur.messages, msg] } });
    }
  },

  applyWorkItemStatus: (workItemId, status) => {
    const cur = get().current;
    if (cur) {
      set({
        current: {
          ...cur,
          work_items: cur.work_items.map(w =>
            w.id === workItemId ? { ...w, status } : w
          ),
        },
      });
    }
  },

  applyTaskStatus: (taskId, status) => {
    const { current, tasks } = get();
    const inList = tasks.some(t => t.id === taskId);
    set({
      current:
        current && current.task.id === taskId
          ? { ...current, task: { ...current.task, status } }
          : current,
      tasks: inList
        ? tasks.map(t => (t.id === taskId ? { ...t, status } : t))
        : tasks,
    });
  },
}));