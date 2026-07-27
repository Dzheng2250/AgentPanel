import { useEffect, useState } from 'react';
import { Bot, Plus, Trash2, Users, X } from 'lucide-react';
import { useAgentStore } from '../stores/useAgentStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { confirm } from '../stores/useConfirmStore';
import { toast } from '../stores/useToastStore';
import type { AgentGroup, AgentProfile, AgentRole, Backend } from '../types';
import { AgentDetailModal } from '../components/agent/AgentDetailModal';
import { Button } from '../components/ui/Button';
import { Field } from '../components/ui/Field';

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
      toast.success('Agent 已创建');
    } catch (e: any) {
      toast.error(`创建失败: ${e.message}`);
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
      toast.success('组已创建');
    } catch (e: any) {
      toast.error(`创建失败: ${e.message}`);
    }
  };

  const onDeleteGroup = async (g: AgentGroup) => {
    if (g.is_builtin) {
      toast.info(`「${g.name}」是 built-in 组，不能删除`);
      return;
    }
    const ok = await confirm({
      title: '删除组',
      message: `删除组「${g.name}」？\n成员关系会被取消，但 agent profile 会保留。`,
      danger: true,
      confirmLabel: '删除',
    });
    if (!ok) return;
    try {
      await deleteGroup(g.id);
    } catch (e: any) {
      toast.error(`删除失败: ${e.message}`);
    }
  };

  const onDeleteProfile = async (p: AgentProfile) => {
    const ok = await confirm({
      title: '删除 Agent',
      message: `删除 ${p.display_name}？\n该角色会从所有组中移除，历史记录仍会保留。`,
      danger: true,
      confirmLabel: '删除',
    });
    if (!ok) return;
    try {
      await deleteProfile(p.id);
      await fetchGroups();
      if (viewingAgent?.id === p.id) setViewingAgent(null);
    } catch (e: any) {
      toast.error(`删除失败: ${e.message}`);
    }
  };

  const onRemoveMember = async (g: AgentGroup, m: { agent_profile_id: string }) => {
    const p = profiles.find(x => x.id === m.agent_profile_id);
    const ok = await confirm({
      title: '移除成员',
      message: `从「${g.name}」移除 ${p?.display_name || m.agent_profile_id}？`,
      danger: true,
      confirmLabel: '移除',
    });
    if (!ok) return;
    try {
      await removeGroupMember(g.id, m.agent_profile_id);
    } catch (e: any) {
      toast.error(`移除失败: ${e.message}`);
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex justify-between items-center mb-6 gap-2 flex-wrap">
        <div className="flex items-center gap-3">
          <h1 className="font-display text-xl font-semibold tracking-wide text-slate-100">
            Groups & Agents
          </h1>
          <span className="badge bg-ink-800 border-line text-slate-400 font-mono">
            {groups.length} 组 · {profiles.length} agent
          </span>
        </div>
        <div className="flex gap-2">
          <Button
            variant="ghost"
            icon={showCreateGroup ? <X size={15} /> : <Users size={15} />}
            onClick={() => setShowCreateGroup(!showCreateGroup)}
          >
            {showCreateGroup ? '取消' : '新建组'}
          </Button>
          <Button
            variant="primary"
            icon={showCreate ? <X size={15} /> : <Bot size={15} />}
            onClick={() => setShowCreate(!showCreate)}
          >
            {showCreate ? '取消' : '自定义 Agent'}
          </Button>
        </div>
      </div>

      {showCreateGroup && (
        <form onSubmit={onCreateGroup} className="card p-4 mb-6 space-y-3 animate-slide-down shadow-lift">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
            <Users size={15} className="text-amber-300" /> 新建组
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="ID (唯一，只能含字母数字和-)">
              <input className="input font-mono text-[13px]" value={newGroup.id}
                onChange={e => setNewGroup({ ...newGroup, id: e.target.value })}
                placeholder="my-team" required />
            </Field>
            <Field label="显示名">
              <input className="input" value={newGroup.name}
                onChange={e => setNewGroup({ ...newGroup, name: e.target.value })}
                placeholder="我的团队" required />
            </Field>
            <Field label="Icon (单字符 emoji)">
              <input className="input" value={newGroup.icon} maxLength={2}
                onChange={e => setNewGroup({ ...newGroup, icon: e.target.value })} />
            </Field>
            <Field label="Scenario 标签">
              <input className="input" value={newGroup.scenario}
                onChange={e => setNewGroup({ ...newGroup, scenario: e.target.value })}
                placeholder="custom" />
            </Field>
            <Field label="描述" className="sm:col-span-2">
              <textarea className="input" rows={2} value={newGroup.description}
                onChange={e => setNewGroup({ ...newGroup, description: e.target.value })} />
            </Field>
            <Field label="初始成员 (按 Ctrl/Cmd 多选，user 默认勾上)" className="sm:col-span-2">
              <select multiple className="input h-28"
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
            </Field>
          </div>
          <div className="flex gap-2 pt-1">
            <Button type="submit" variant="primary">创建组</Button>
            <Button type="button" variant="ghost" onClick={() => setShowCreateGroup(false)}>取消</Button>
          </div>
        </form>
      )}

      {showCreate && (
        <form onSubmit={onCreateProfile} className="card p-4 mb-6 space-y-3 animate-slide-down shadow-lift">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
            <Bot size={15} className="text-amber-300" /> 新建自定义 Agent
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="ID (唯一)">
              <input className="input font-mono text-[13px]" value={newProfile.id}
                onChange={e => setNewProfile({ ...newProfile, id: e.target.value })} required />
            </Field>
            <Field label="显示名">
              <input className="input" value={newProfile.display_name}
                onChange={e => setNewProfile({ ...newProfile, display_name: e.target.value })} required />
            </Field>
            <Field label="Backend">
              <select className="input" value={newProfile.backend}
                onChange={e => setNewProfile({ ...newProfile, backend: e.target.value as Backend })}>
                <option value="claude-code">claude-code</option>
                <option value="codex">codex</option>
                <option value="opencode">opencode</option>
              </select>
            </Field>
            <Field label="能力标签 (逗号分隔)">
              <input className="input" value={newProfile.capabilities}
                onChange={e => setNewProfile({ ...newProfile, capabilities: e.target.value })}
                placeholder="python, react, ml" />
            </Field>
            <Field label="Git 用户名">
              <input className="input" value={newProfile.git_user_name}
                onChange={e => setNewProfile({ ...newProfile, git_user_name: e.target.value })} />
            </Field>
            <Field label="Git 邮箱">
              <input className="input font-mono text-[13px]" value={newProfile.git_user_email}
                onChange={e => setNewProfile({ ...newProfile, git_user_email: e.target.value })} />
            </Field>
          </div>
          <Field label="协作职责描述（会公开给组内 Agent）">
            <textarea className="input" rows={2} value={newProfile.description}
              onChange={e => setNewProfile({ ...newProfile, description: e.target.value })}
              placeholder="例如：负责相声中的捧哏，根据逗哏内容接话" />
          </Field>
          <Field label="System Prompt">
            <textarea className="input font-mono text-[13px]" rows={6} value={newProfile.system_prompt}
              onChange={e => setNewProfile({ ...newProfile, system_prompt: e.target.value })}
              placeholder="你是 ..." />
          </Field>
          <div className="flex gap-2 pt-1">
            <Button type="submit" variant="primary">创建 Agent</Button>
            <Button type="button" variant="ghost" onClick={() => setShowCreate(false)}>取消</Button>
          </div>
        </form>
      )}

      {/* 组列表 */}
      <div className="space-y-4">
        {groups.map((g, gi) => (
          <div
            key={g.id}
            className="card p-4 animate-fade-up"
            style={{ animationDelay: `${Math.min(gi, 8) * 45}ms` }}
          >
            <div className="flex items-center gap-3 mb-2.5">
              <div className="w-9 h-9 rounded-lg bg-ink-800 border border-line flex items-center justify-center text-lg flex-shrink-0">
                {g.icon}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <h2 className="font-display font-semibold text-slate-100">{g.name}</h2>
                  {g.is_builtin && (
                    <span className="badge bg-amber-500/10 border-amber-500/25 text-amber-300">built-in</span>
                  )}
                  <span className="badge bg-ink-800 border-line text-slate-500 font-mono">{g.scenario}</span>
                </div>
                <p className="text-xs text-slate-500 mt-0.5 line-clamp-1">{g.description}</p>
              </div>
              {!g.is_builtin && (
                <button
                  className="w-7 h-7 rounded-md flex items-center justify-center text-red-400/70
                    hover:text-red-300 hover:bg-red-500/10 transition-colors flex-shrink-0"
                  title="删除组"
                  onClick={() => onDeleteGroup(g)}
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>

            <div className="grid gap-2 sm:grid-cols-2">
              {g.members.map(m => {
                const p = profiles.find(x => x.id === m.agent_profile_id);
                const color = p?.color || '#64748b';
                return (
                  <div
                    key={m.agent_profile_id}
                    className="group bg-ink-800 border border-line rounded-md p-2 flex items-center gap-2.5 transition-colors hover:border-line-strong"
                    style={{ borderLeftColor: color, borderLeftWidth: 2 }}
                  >
                    <span className="text-lg flex-shrink-0">{p?.avatar_emoji || '🤖'}</span>
                    <div className="flex-1 min-w-0">
                      <div className="text-sm text-slate-200 truncate">{p?.display_name || m.agent_profile_id}</div>
                      <div className="font-mono text-[10px] text-slate-500 truncate">{m.role_in_group}</div>
                    </div>
                    {m.agent_profile_id !== 'user' && m.agent_profile_id !== 'coordinator' && (
                      <button
                        className="w-6 h-6 rounded flex items-center justify-center text-slate-600 opacity-0
                          group-hover:opacity-100 hover:text-red-300 hover:bg-red-500/10 transition-all flex-shrink-0"
                        title="从组里移除"
                        onClick={() => onRemoveMember(g, m)}
                      >
                        <X size={13} />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>

            <div className="mt-2.5">
              <select
                className="input text-sm py-1.5"
                value=""
                onChange={async (e) => {
                  const v = e.target.value;
                  if (v) {
                    try {
                      await addGroupMember(g.id, { agent_profile_id: v });
                    } catch (err: any) {
                      toast.error(`添加失败: ${err.message}`);
                    }
                  }
                }}
              >
                <option value="">+ 添加 agent 到组…</option>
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

      {/* Profile 网格 */}
      <h2 className="font-display text-base font-semibold text-slate-100 mt-8 mb-3">
        所有 Agent Profiles
      </h2>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {profiles.map((p, pi) => (
          <div
            key={p.id}
            className="group card relative overflow-hidden p-3 flex items-center gap-3 cursor-pointer
              transition-all duration-200 hover:-translate-y-0.5 hover:border-line-strong hover:shadow-lift animate-fade-up"
            style={{ animationDelay: `${Math.min(pi, 8) * 40}ms` }}
            onClick={() => setViewingAgent(p)}
            title="点击查看详情"
          >
            {/* 顶部 agent 色条 */}
            <span
              className="absolute left-0 right-0 top-0 h-[2px]"
              style={{ background: `linear-gradient(90deg, ${p.color || '#64748b'}88, transparent)` }}
            />
            <div
              className="w-10 h-10 rounded-lg flex items-center justify-center text-xl flex-shrink-0"
              style={{
                backgroundColor: (p.color || '#64748b') + '1f',
                border: `1.5px solid ${(p.color || '#64748b')}55`,
              }}
            >
              {p.avatar_emoji}
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-sm text-slate-200 truncate font-medium">{p.display_name}</div>
              <div className="mt-0.5 flex items-center gap-1.5 flex-wrap">
                <span className="badge bg-ink-800 border-line text-slate-500">{p.role}</span>
                <span className={`badge ${
                  p.is_builtin
                    ? 'bg-amber-500/10 border-amber-500/25 text-amber-300/80'
                    : 'bg-sky-500/10 border-sky-500/25 text-sky-300/80'
                }`}>
                  {p.is_builtin ? 'built-in' : 'custom'}
                </span>
              </div>
            </div>
            {!p.is_builtin && (
              <button
                className="w-6 h-6 rounded flex items-center justify-center text-slate-600 opacity-0
                  group-hover:opacity-100 hover:text-red-300 hover:bg-red-500/10 transition-all flex-shrink-0"
                title="删除 Agent"
                onClick={async (e) => {
                  e.stopPropagation();
                  await onDeleteProfile(p);
                }}
              >
                <X size={13} />
              </button>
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
