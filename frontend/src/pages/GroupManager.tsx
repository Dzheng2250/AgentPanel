import { useEffect, useState } from 'react';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import type { AgentGroup, AgentProfile, AgentRole, Backend } from '../types';
import { AgentDetailModal } from '../components/agent/AgentDetailModal';

export function GroupManager() {
  useWebSocket();
  const { groups, profiles, fetchGroups, fetchProfiles, addGroupMember, removeGroupMember, createProfile, deleteProfile } = useAgentStore();

  const [showCreate, setShowCreate] = useState(false);
  const [newProfile, setNewProfile] = useState<{
    id: string; display_name: string; role: AgentRole; backend: Backend;
    capabilities: string; system_prompt: string;
    git_user_name: string; git_user_email: string;
  }>({
    id: '', display_name: '', role: 'custom', backend: 'claude-code',
    capabilities: '', system_prompt: '',
    git_user_name: '', git_user_email: 'claude@anthropic.com',
  });
  const [selectedGroup, setSelectedGroup] = useState<string | null>(null);
  const [showAddMember, setShowAddMember] = useState<string | null>(null);
  const [viewingAgent, setViewingAgent] = useState<AgentProfile | null>(null);

  useEffect(() => { fetchGroups(); fetchProfiles(); }, [fetchGroups, fetchProfiles]);

  const onCreateProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProfile.id || !newProfile.display_name) return;
    try {
      await createProfile({
        ...newProfile,
        capabilities: newProfile.capabilities.split(',').map(s => s.trim()).filter(Boolean),
      });
      setNewProfile({ ...newProfile, id: '', display_name: '', capabilities: '', system_prompt: '' });
      setShowCreate(false);
    } catch (e: any) {
      alert(`创建失败: ${e.message}`);
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex justify-between items-center mb-6">
        <h1 className="text-2xl font-bold text-slate-100">🛠️ Groups & Agents</h1>
        <button className="btn btn-primary" onClick={() => setShowCreate(!showCreate)}>
          {showCreate ? '取消' : '+ 自定义 Agent'}
        </button>
      </div>

      {showCreate && (
        <form onSubmit={onCreateProfile} className="card mb-6 space-y-3">
          <h3 className="text-sm font-bold text-slate-300">新建自定义 Agent</h3>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs text-slate-400">ID (唯一)</label>
              <input className="input mt-1 text-sm" value={newProfile.id}
                onChange={e => setNewProfile({ ...newProfile, id: e.target.value })} required />
            </div>
            <div>
              <label className="text-xs text-slate-400">显示名</label>
              <input className="input mt-1 text-sm" value={newProfile.display_name}
                onChange={e => setNewProfile({ ...newProfile, display_name: e.target.value })} required />
            </div>
            <div>
              <label className="text-xs text-slate-400">Backend</label>
              <select className="input mt-1 text-sm" value={newProfile.backend}
                onChange={e => setNewProfile({ ...newProfile, backend: e.target.value as Backend })}>
                <option value="claude-code">claude-code</option>
                <option value="codex">codex</option>
                <option value="opencode">opencode</option>
              </select>
            </div>
            <div>
              <label className="text-xs text-slate-400">能力标签 (逗号分隔)</label>
              <input className="input mt-1 text-sm" value={newProfile.capabilities}
                onChange={e => setNewProfile({ ...newProfile, capabilities: e.target.value })}
                placeholder="python, react, ml" />
            </div>
            <div>
              <label className="text-xs text-slate-400">Git 用户名</label>
              <input className="input mt-1 text-sm" value={newProfile.git_user_name}
                onChange={e => setNewProfile({ ...newProfile, git_user_name: e.target.value })} />
            </div>
            <div>
              <label className="text-xs text-slate-400">Git 邮箱</label>
              <input className="input mt-1 text-sm" value={newProfile.git_user_email}
                onChange={e => setNewProfile({ ...newProfile, git_user_email: e.target.value })} />
            </div>
          </div>
          <div>
            <label className="text-xs text-slate-400">System Prompt</label>
            <textarea className="input mt-1 text-sm font-mono" rows={6} value={newProfile.system_prompt}
              onChange={e => setNewProfile({ ...newProfile, system_prompt: e.target.value })}
              placeholder="你是 ..."
            />
          </div>
          <button type="submit" className="btn btn-primary">创建</button>
        </form>
      )}

      <div className="space-y-4">
        {groups.map(g => (
          <div key={g.id} className="card">
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-bold text-slate-100">
                {g.icon} {g.name}
                {g.is_builtin && <span className="ml-2 text-xs text-slate-500">built-in</span>}
              </h2>
              <span className="text-xs text-slate-500">{g.scenario}</span>
            </div>
            <p className="text-sm text-slate-400 mb-3">{g.description}</p>

            <div className="grid grid-cols-2 gap-2">
              {g.members.map(m => {
                const p = profiles.find(p => p.id === m.agent_profile_id);
                return (
                  <div key={m.agent_profile_id} className="bg-slate-800 rounded p-2 flex items-start gap-2">
                    <div className="text-lg" style={{ color: p?.color || '#64748b' }}>
                      {p?.avatar_emoji || '🤖'}
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-sm text-slate-200">{p?.display_name || m.agent_profile_id}</div>
                      <div className="text-xs text-slate-500">{m.role_in_group}</div>
                    </div>
                    {m.agent_profile_id !== 'user' && m.agent_profile_id !== 'coordinator' && (
                      <button
                        className="text-xs text-red-400 hover:text-red-300"
                        title="从组里移除"
                        onClick={() => {
                          if (confirm(`从 ${g.name} 移除 ${p?.display_name || m.agent_profile_id}?`)) {
                            removeGroupMember(g.id, m.agent_profile_id);
                          }
                        }}
                      >×</button>
                    )}
                  </div>
                );
              })}
            </div>

            <div className="mt-3">
              <select
                className="input text-sm"
                value={showAddMember === g.id ? '__selecting' : ''}
                onChange={async (e) => {
                  const v = e.target.value;
                  if (v && v !== '__selecting') {
                    await addGroupMember(g.id, { agent_profile_id: v });
                  }
                }}
              >
                <option value="">+ 添加 agent 到组...</option>
                {profiles
                  .filter(p => !g.members.find(m => m.agent_profile_id === p.id))
                  .map(p => (
                    <option key={p.id} value={p.id}>
                      {p.avatar_emoji} {p.display_name} ({p.id})
                    </option>
                  ))
                }
              </select>
            </div>
          </div>
        ))}
      </div>

      <h2 className="text-lg font-bold text-slate-100 mt-8 mb-3">所有 Agent Profiles</h2>
      <div className="grid grid-cols-3 gap-2">
        {profiles.map(p => (
          <div
            key={p.id}
            className="card flex items-center gap-2 cursor-pointer hover:border-slate-600"
            onClick={() => setViewingAgent(p)}
            title="点击查看详情"
          >
            <div className="text-2xl" style={{ color: p.color || '#64748b' }}>
              {p.avatar_emoji}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm text-slate-200 truncate">{p.display_name}</div>
              <div className="text-xs text-slate-500">
                {p.role} · {p.is_builtin ? 'built-in' : 'custom'}
              </div>
            </div>
            {!p.is_builtin && (
              <button
                className="text-xs text-red-400 hover:text-red-300"
                onClick={(e) => {
                  e.stopPropagation();
                  if (confirm(`删除 ${p.display_name}?`)) deleteProfile(p.id);
                }}
              >×</button>
            )}
          </div>
        ))}
      </div>

      {viewingAgent && (
        <AgentDetailModal
          profile={viewingAgent}
          onClose={() => setViewingAgent(null)}
        />
      )}
    </div>
  );
}