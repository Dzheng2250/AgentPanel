import { create } from 'zustand';
import type { AgentProfile, AgentGroup } from '../types';
import { api } from '../lib/api';

interface AgentState {
  profiles: AgentProfile[];
  groups: AgentGroup[];

  fetchProfiles: () => Promise<void>;
  fetchGroups: () => Promise<void>;
  createProfile: (body: Parameters<typeof api.createProfile>[0]) => Promise<AgentProfile>;
  deleteProfile: (id: string) => Promise<void>;
  createGroup: (body: Parameters<typeof api.createGroup>[0]) => Promise<AgentGroup>;
  deleteGroup: (id: string) => Promise<void>;
  addGroupMember: (gid: string, body: { agent_profile_id: string; role_in_group?: string }) => Promise<void>;
  removeGroupMember: (gid: string, aid: string) => Promise<void>;
}

export const useAgentStore = create<AgentState>((set, get) => ({
  profiles: [],
  groups: [],

  fetchProfiles: async () => {
    const profiles = await api.listProfiles();
    set({ profiles });
  },

  fetchGroups: async () => {
    const groups = await api.listGroups();
    set({ groups });
  },

  createProfile: async (body) => {
    const p = await api.createProfile(body);
    set({ profiles: [...get().profiles, p] });
    return p;
  },

  deleteProfile: async (id) => {
    await api.deleteProfile(id);
    set({ profiles: get().profiles.filter(p => p.id !== id) });
  },

  createGroup: async (body) => {
    const g = await api.createGroup(body);
    set({ groups: [...get().groups, g] });
    return g;
  },

  deleteGroup: async (id) => {
    await api.deleteGroup(id);
    set({ groups: get().groups.filter(g => g.id !== id) });
  },

  addGroupMember: async (gid, body) => {
    await api.addGroupMember(gid, body);
    await get().fetchGroups();
  },

  removeGroupMember: async (gid, aid) => {
    await api.removeGroupMember(gid, aid);
    await get().fetchGroups();
  },
}));
