import type { AgentProfile } from '../../types';

interface Props {
  profile: AgentProfile;
  onClose: () => void;
}

export function AgentDetailModal({ profile, onClose }: Props) {
  return (
    <div
      className="fixed inset-0 bg-black/60 z-50 flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="bg-slate-900 border border-slate-700 rounded-lg max-w-3xl w-full max-h-[90vh] overflow-auto"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center gap-4 p-5 border-b border-slate-800"
             style={{ borderTopColor: profile.color || '#64748b',
                      borderTopWidth: '3px' }}>
          <div className="text-4xl" style={{ color: profile.color || '#64748b' }}>
            {profile.avatar_emoji || '🤖'}
          </div>
          <div className="flex-1">
            <h2 className="text-xl font-bold text-slate-100">{profile.display_name}</h2>
            <div className="text-sm text-slate-500">
              <code className="text-xs">{profile.id}</code> · {profile.role}
              {profile.is_builtin && <span className="ml-2 badge bg-slate-800 text-slate-400">built-in</span>}
            </div>
          </div>
          <button
            className="text-slate-400 hover:text-slate-100 text-2xl"
            onClick={onClose}
            title="关闭"
          >×</button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4">
          {/* Meta grid */}
          <div className="grid grid-cols-2 gap-3 text-sm">
            <Field label="Backend" value={profile.backend} />
            <Field label="Capabilities"
                   value={profile.capabilities.length > 0
                          ? profile.capabilities.join(', ')
                          : '(none)'} />
            <Field label="Git User" value={profile.git_user_name} />
            <Field label="Git Email" value={profile.git_user_email} mono />
            <Field label="Created" value={profile.created_at} mono />
            <Field label="Updated" value={profile.updated_at} mono />
          </div>

          {profile.description && (
            <Section title="Description">
              <p className="text-sm text-slate-300">{profile.description}</p>
            </Section>
          )}

          <Section title="System Prompt">
            <pre className="text-xs font-mono text-slate-200 bg-slate-950
                          border border-slate-800 rounded p-3 max-h-96
                          overflow-auto whitespace-pre-wrap">
              {profile.system_prompt || '(empty — click "edit" in GroupManager to set)'}
            </pre>
            <div className="mt-1 text-xs text-slate-500">
              {profile.system_prompt.length} chars
            </div>
          </Section>
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-slate-800 text-xs text-slate-500
                        flex justify-between">
          <span>Agent ID: <code>{profile.id}</code></span>
          <button className="btn btn-secondary" onClick={onClose}>关闭</button>
        </div>
      </div>
    </div>
  );
}

function Field({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`text-slate-200 ${mono ? 'font-mono text-xs' : ''}`}>{value}</div>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="text-xs uppercase tracking-wider text-slate-500 mb-2">{title}</h3>
      {children}
    </div>
  );
}