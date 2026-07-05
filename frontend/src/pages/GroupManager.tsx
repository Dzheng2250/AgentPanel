import { useEffect, useState } from 'react';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import type { AgentGroup, AgentProfile, AgentRole, Backend } from '../types';
import { AgentDetailModal } from '../components/agent/AgentDetailModal';

export function GroupManager() {
  useWebSocket();
  const {
    groups, profiles,
    fetchGroups, fetchProfiles,
    addGroupMember, removeGroupMember,
    createProfile, deleteProfile,
    createGroup, deleteGroup,
  } = useAgentStore();

  const [showCreate, setShowCreate] = useState(false);
  const [showCreateGroup, setShowCreateGroup] = useState(false);
  const [newProfile, setNewProfile] = useState<{
    id: string; display_name: string; role: AgentRole; backend: Backend;
    capabilities: string; description: string; system_prompt: string;
    git_user_name: string; git_user_email: string;
  }>({
    id: '', display_name: '', role: 'custom', backend: 'claude-code',
    capabilities: '', description: '', system_prompt: '',
    git_user_name: '', git_user_email: 'claude@anthropic.com',
  });
  const [newGroup, setNewGroup] = useState<{
    id: string; name: string; description: string; scenario: string; icon: string;
    memberIds: string[];
  }>({
    id: '', name: '', description: '', scenario: 'custom', icon: '✨',
    memberIds: ['user'],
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
      setNewProfile({ ...newProfile, id: '', display_name: '', capabilities: '', description: '', system_prompt: '' });
      setShowCreate(false);
    } catch (e: any) {
      alert(`创建失败: ${e.message}`);
    }
  };

  const onCreateGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newGroup.id || !newGroup.name) return;
    try {
      await createGroup({
        id: newGroup.id,
        name: newGroup.name,
        description: newGroup.description,
        scenario: newGroup.scenario,
        icon: newGroup.icon,
        members: newGroup.memberIds,
      });
      setNewGroup({ id: '', name: '', description: '', scenario: 'custom', icon: '✨', memberIds: ['user'] });
      setShowCreateGroup(false);
    } catch (e: any) {
      alert(`创建失败: ${e.message}`);
    }
  };

  const onDeleteGroup = async (g: AgentGroup) => {
    if (g.is_builtin) {
      alert(`「${g.name}」是 built-in 组，不能删除。`);
      return;
    }
    if (!confirm(`删除组「${g.name}」?成员关系会被取消，但 agent profile 会保留。`)) return;
    try {
      await deleteGroup(g.id);
    } catch (e: any) {
      alert(`删除失败: ${e.message}`);
    }
  };
  const onDeleteProfile = async (p: AgentProfile) => {
    if (!confirm(`删除 ${p.display_name}? 该角色会从所有组中移除，历史记录仍会保留。`)) return;
    try {
      await deleteProfile(p.id);
      await fetchGroups();
      if (viewingAgent?.id === p.id) setViewingAgent(null);
    } catch (e: any) {
      alert(`删除失败: ${e.message}`);
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex justify-between items-center mb-6 gap-2 flex-wrap">
        <h1 className="text-2xl font-bold text-slate-100">🛠️ Groups & Agents</h1>
        <div className="flex gap-2">
          <button className="btn btn-ghost" onClick={() => setShowCreateGroup(!showCreateGroup)}>
            {showCreateGroup ? '取消' : '+ 新建组'}
          </button>
          <button className="btn btn-primary" onClick={() => setShowCreate(!showCreate)}>
            {showCreate ? '取消' : '+ 自定义 Agent'}
          </button>
        </div>
      </div>

      {showCreateGroup && (
        <form onSubmit={onCreateGroup} className="card mb-6 space-y-3">
          <h3 className="text-sm font-bold text-slate-300">新建组</h3>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs text-slate-400">ID (唯一，只能含字母数字和-)</label>
              <input className="input mt-1 text-sm" value={newGroup.id}
                onChange={e => setNewGroup({ ...newGroup, id: e.target.value })}
                placeholder="my-team"
                required />
            </div>
            <div>
              <label className="text-xs text-slate-400">显示名</label>
              <input className="input mt-1 text-sm" value={newGroup.name}
                onChange={e => setNewGroup({ ...newGroup, name: e.target.value })}
                placeholder="我的团队"
                required />
            </div>
            <div>
              <label className="text-xs text-slate-400">Icon (单字符 emoji)</label>
              <input className="input mt-1 text-sm" value={newGroup.icon} maxLength={2}
                onChange={e => setNewGroup({ ...newGroup, icon: e.target.value })} />
            </div>
            <div>
              <label className="text-xs text-slate-400">Scenario 标签</label>
              <input className="input mt-1 text-sm" value={newGroup.scenario}
                onChange={e => setNewGroup({ ...newGroup, scenario: e.target.value })}
                placeholder="custom" />
            </div>
            <div className="col-span-2">
              <label className="text-xs text-slate-400">描述</label>
              <textarea className="input mt-1 text-sm" rows={2} value={newGroup.description}
                onChange={e => setNewGroup({ ...newGroup, description: e.target.value })} />
            </div>
            <div className="col-span-2">
              <label className="text-xs text-slate-400">初始成员 (按 Ctrl/Cmd 多选,user 默认勾上)</label>
              <select multiple className="input mt-1 text-sm h-28"
                value={newGroup.memberIds}
                onChange={e => setNewGroup({
                  ...newGroup,
                  memberIds: Array.from(e.target.selectedOptions).map(o => o.value),
                })}>
                {profiles.map(p => (
                  <option key={p.id} value={p.id}>
                    {p.avatar_emoji} {p.display_name} ({p.id})
                  </option>
                ))}
              </select>
            </div>
          </div>
          <button type="submit" className="btn btn-primary">创建组</button>
        </form>
      )}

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
            <label className="text-xs text-slate-400">协作职责描述（会公开给组内 Agent）</label>
            <textarea className="input mt-1 text-sm" rows={2} value={newProfile.description}
              onChange={e => setNewProfile({ ...newProfile, description: e.target.value })}
              placeholder="例如：负责相声中的捧哏，根据逗哏内容接话" />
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
              <div className="flex items-center gap-2">
                <span className="text-xs text-slate-500">{g.scenario}</span>
                {!g.is_builtin && (
                  <button
                    className="text-xs text-red-400 hover:text-red-300"
                    title="删除组"
                    onClick={() => onDeleteGroup(g)}
                  >🗑️ 删除组</button>
                )}
              </div>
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
                onClick={async (e) => {
                  e.stopPropagation();
                  await onDeleteProfile(p);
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
