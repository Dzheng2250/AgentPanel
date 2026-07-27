import { X } from 'lucide-react';
import type { AgentProfile } from '../../types';
import { Modal } from '../ui/Modal';
import { Button } from '../ui/Button';

interface Props {
  profile: AgentProfile;
  onClose: () => void;
}

export function AgentDetailModal({ profile, onClose }: Props) {
  const color = profile.color || '#64748b';

  return (
    <Modal onClose={onClose} maxWidthClass="max-w-3xl">
      {/* 顶部 agent 色渐变条 */}
      <div
        className="h-1 rounded-t-xl flex-shrink-0"
        style={{ background: `linear-gradient(90deg, ${color}, transparent)` }}
      />

      {/* Header */}
      <div className="flex items-center gap-4 p-5 border-b border-line flex-shrink-0">
        <div
          className="w-12 h-12 rounded-lg flex items-center justify-center text-2xl flex-shrink-0"
          style={{ backgroundColor: color + '1f', border: `1.5px solid ${color}55` }}
        >
          {profile.avatar_emoji || '🤖'}
        </div>
        <div className="flex-1 min-w-0">
          <h2 className="font-display text-lg font-semibold text-slate-100">{profile.display_name}</h2>
          <div className="mt-1 flex items-center gap-2 flex-wrap">
            <code className="font-mono text-[11px] bg-ink-800 border border-line rounded px-1.5 py-0.5 text-slate-400">
              {profile.id}
            </code>
            <span className="badge bg-ink-800 border-line text-slate-400">{profile.role}</span>
            {profile.is_builtin && (
              <span className="badge bg-amber-500/10 border-amber-500/25 text-amber-300">built-in</span>
            )}
          </div>
        </div>
        <button
          className="btn btn-ghost px-2 flex-shrink-0"
          onClick={onClose}
          title="关闭 (Esc)"
        >
          <X size={16} />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-auto p-5 space-y-5">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
          <Field label="Backend" value={profile.backend} />
          <Field
            label="Capabilities"
            value={profile.capabilities.length > 0 ? profile.capabilities.join(', ') : '(none)'}
          />
          <Field label="Git User" value={profile.git_user_name || '—'} />
          <Field label="Git Email" value={profile.git_user_email} mono />
          <Field label="Created" value={new Date(profile.created_at).toLocaleString()} mono />
          <Field label="Updated" value={new Date(profile.updated_at).toLocaleString()} mono />
        </div>

        {profile.description && (
          <Section title="Description">
            <p className="text-sm text-slate-300 leading-relaxed">{profile.description}</p>
          </Section>
        )}

        <Section title="System Prompt">
          <pre className="code-block p-3 max-h-96 overflow-auto whitespace-pre-wrap">
            {profile.system_prompt || '(empty — click "edit" in GroupManager to set)'}
          </pre>
          <div className="mt-1 font-mono text-[10px] text-slate-600">
            {profile.system_prompt.length} chars
          </div>
        </Section>
      </div>

      {/* Footer */}
      <div className="px-5 py-3 border-t border-line flex justify-between items-center flex-shrink-0">
        <span className="text-xs text-slate-500">
          Agent ID: <code className="font-mono">{profile.id}</code>
        </span>
        <Button variant="secondary" size="sm" onClick={onClose}>关闭</Button>
      </div>
    </Modal>
  );
}

function Field({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wider text-slate-500">{label}</div>
      <div className={`mt-0.5 text-slate-200 ${mono ? 'font-mono text-xs' : ''}`}>{value}</div>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="text-[10px] uppercase tracking-[.14em] text-slate-500 mb-2">{title}</h3>
      {children}
    </div>
  );
}
