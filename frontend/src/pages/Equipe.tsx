import { useState, useEffect } from 'react'
import { Users, Plus, Trash2, X, Eye, EyeOff, Shield, User as UserIcon, Building2 } from 'lucide-react'
import api, { apiError } from '../services/api'
import { useI18n } from '../i18n'
import HelpLink from '../components/HelpLink'

interface Member {
  id: string
  username: string
  full_name: string | null
  role: string
  is_active: boolean
  allowed_modules: string[] | null
}

interface ClientLite {
  id: string
  brand_name: string
}

// Módulos que o admin pode liberar por usuário (bate com AVAILABLE_MODULES do backend)
export default function Equipe() {
  const { t } = useI18n()
  const MODULES: { key: string; label: string }[] = [
    { key: 'whatsapp', label: 'WhatsApp' },
    { key: 'instagram', label: 'Instagram' },
    { key: 'ads', label: 'Meta Ads' },
    { key: 'ia', label: t('Assistente de IA', 'AI Assistant') },
  ]
  const myId = localStorage.getItem('user_id') || ''
  const [members, setMembers] = useState<Member[]>([])
  const [seats, setSeats] = useState<{ used: number; limit: number | null } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const [showCreate, setShowCreate] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [role, setRole] = useState('agent')
  const [showPwd, setShowPwd] = useState(false)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')

  // Módulos na criação (para agente): null = todos; senão lista escolhida
  const [createModules, setCreateModules] = useState<Set<string>>(new Set())
  const [createAllModules, setCreateAllModules] = useState(true)
  const [createClientIds, setCreateClientIds] = useState<Set<string>>(new Set())

  // Editar módulos de um membro existente
  const [modulesMember, setModulesMember] = useState<Member | null>(null)
  const [moduleDraft, setModuleDraft] = useState<Set<string>>(new Set())
  const [moduleAll, setModuleAll] = useState(true)
  const [savingModules, setSavingModules] = useState(false)

  // Módulos que a conta tem liberado (o resto a agência/super admin bloqueou)
  const [accountBlocked, setAccountBlocked] = useState<string[]>([])

  // Atribuição de empresas (agência)
  const [isAgency, setIsAgency] = useState(false)
  const [clients, setClients] = useState<ClientLite[]>([])
  const [assignMember, setAssignMember] = useState<Member | null>(null)
  const [assignedIds, setAssignedIds] = useState<Set<string>>(new Set())
  const [savingAssign, setSavingAssign] = useState(false)

  // Módulos oferecíveis = catálogo menos os bloqueados na conta
  const availableModules = MODULES.filter((m) => !accountBlocked.includes(m.key))

  useEffect(() => { load() }, [])

  async function load() {
    setLoading(true)
    try {
      const { data } = await api.get('/auth/users')
      setMembers(data)
      api.get('/auth/users/seats').then((r) => setSeats(r.data)).catch(() => setSeats(null))
      try {
        const me = (await api.get('/auth/me')).data
        setAccountBlocked(me.blocked_modules || [])
        if (me.plan_type === 'agencia') {
          setIsAgency(true)
          const list = (await api.get('/auth/clients')).data
          setClients(list.map((c: any) => ({ id: c.id, brand_name: c.brand_name })))
        }
      } catch { /* não é agência ou sem permissão */ }
    } catch {
      setError(t('Erro ao carregar a equipe.', 'Failed to load the team.'))
    } finally {
      setLoading(false)
    }
  }

  async function openAssign(m: Member) {
    setAssignMember(m)
    setAssignedIds(new Set())
    try {
      const { data } = await api.get(`/auth/clients/assignments/${m.id}`)
      setAssignedIds(new Set(data.client_ids))
    } catch { /* começa vazio */ }
  }

  function toggleAssign(id: string) {
    setAssignedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function saveAssignments() {
    if (!assignMember) return
    setSavingAssign(true)
    try {
      await api.put(`/auth/clients/assignments/${assignMember.id}`, {
        client_ids: [...assignedIds],
      })
      setAssignMember(null)
    } catch (err: any) {
      alert(apiError(err, t('Erro ao salvar atribuições.', 'Failed to save assignments.')))
    } finally {
      setSavingAssign(false)
    }
  }

  function openCreate() {
    setUsername(''); setPassword(''); setFullName(''); setRole('agent')
    setCreateModules(new Set()); setCreateAllModules(true); setCreateClientIds(new Set())
    setCreateError(''); setShowCreate(true)
  }

  function toggleCreateModule(key: string) {
    setCreateModules((prev) => {
      const next = new Set(prev)
      next.has(key) ? next.delete(key) : next.add(key)
      return next
    })
  }
  function toggleCreateClient(id: string) {
    setCreateClientIds((prev) => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }

  async function handleCreate(e: React.SyntheticEvent) {
    e.preventDefault()
    setCreateError('')
    if (!username.trim() || password.length < 6) {
      setCreateError(t('Preencha usuário e uma senha de no mínimo 6 caracteres.', 'Enter a username and a password of at least 6 characters.'))
      return
    }
    setCreating(true)
    try {
      await api.post('/auth/users', {
        username: username.trim(),
        password,
        full_name: fullName.trim() || null,
        role,
        // Só manda módulos para agente e quando NÃO for "todos"
        allowed_modules: role === 'agent' && !createAllModules ? [...createModules] : null,
        client_ids: isAgency && role === 'agent' ? [...createClientIds] : [],
      })
      setShowCreate(false)
      await load()
    } catch (err: any) {
      setCreateError(apiError(err, t('Erro ao criar membro.', 'Failed to create member.')))
    } finally {
      setCreating(false)
    }
  }

  // ---- Editar módulos de um membro existente ----
  function openModules(m: Member) {
    setModulesMember(m)
    setModuleAll(m.allowed_modules === null)
    setModuleDraft(new Set(m.allowed_modules || []))
  }
  function toggleModuleDraft(key: string) {
    setModuleDraft((prev) => {
      const next = new Set(prev)
      next.has(key) ? next.delete(key) : next.add(key)
      return next
    })
  }
  async function saveMemberModules() {
    if (!modulesMember) return
    setSavingModules(true)
    try {
      await api.put(`/auth/users/${modulesMember.id}/modules`, {
        allowed_modules: moduleAll ? null : [...moduleDraft],
      })
      setModulesMember(null)
      await load()
    } catch (err: any) {
      alert(apiError(err, t('Erro ao salvar módulos.', 'Failed to save modules.')))
    } finally {
      setSavingModules(false)
    }
  }

  async function handleDelete(id: string) {
    if (!confirm(t('Remover este membro da equipe?', 'Remove this team member?'))) return
    try {
      await api.delete(`/auth/users/${id}`)
      await load()
    } catch (err: any) {
      alert(apiError(err, t('Erro ao remover.', 'Failed to remove.')))
    }
  }

  const active = members.filter((m) => m.is_active)

  return (
    <div className="max-w-3xl mx-auto">
      <div className="flex flex-wrap lg:flex-nowrap items-start justify-between max-lg:gap-3 mb-6">
        <div>
          <h1 className="text-xl font-semibold text-ink flex items-center gap-2">
            <Users size={20} className="text-indigo-400" />
            {t('Equipe', 'Team')}
          </h1>
          <p className="text-ink-4 text-sm mt-0.5">{t('Gerencie os usuários que acessam esta conta.', 'Manage the users who access this account.')}</p>
          {seats?.limit != null && (
            <p className={`text-xs mt-1 ${seats.used >= seats.limit ? 'text-amber-300' : 'text-ink-4'}`}>
              {t(`Usuários: ${seats.used} de ${seats.limit} do plano`, `Users: ${seats.used} of ${seats.limit} on the plan`)}
              {seats.used >= seats.limit && ` · ${t('troque de plano para adicionar mais', 'change plans to add more')}`}
            </p>
          )}
          <HelpLink section="equipe" className="mt-1" />
        </div>
        <button
          onClick={openCreate}
          disabled={seats?.limit != null && seats.used >= seats.limit}
          title={seats?.limit != null && seats.used >= seats.limit ? t('O plano não tem mais vagas de usuário.', 'The plan has no more user seats.') : undefined}
          className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 disabled:hover:bg-indigo-600 text-white text-sm font-semibold rounded-lg transition-colors"
        >
          <Plus size={15} />
          {t('Novo Membro', 'New Member')}
        </button>
      </div>

      {error && <div className="mb-5 bg-red-900/20 border border-red-500/20 text-red-400 text-sm rounded-lg px-4 py-3">{error}</div>}

      {loading ? (
        <p className="text-center text-ink-4 text-sm py-10">{t('Carregando…', 'Loading…')}</p>
      ) : (
        <div className="space-y-2">
          {active.map((m) => (
            <div key={m.id} className="bg-card rounded-xl border border-white/[0.06] p-4 flex items-center gap-3">
              <div className="w-9 h-9 rounded-full bg-white/[0.06] flex items-center justify-center text-xs font-bold text-ink-3 shrink-0">
                {(m.full_name || m.username).charAt(0).toUpperCase()}
              </div>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <p className="text-sm font-semibold text-ink">{m.full_name || m.username}</p>
                  <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border flex items-center gap-1 ${
                    m.role === 'admin'
                      ? 'text-amber-400 bg-amber-900/20 border-amber-500/20'
                      : 'text-blue-400 bg-blue-900/20 border-blue-500/20'
                  }`}>
                    {m.role === 'admin' ? <Shield size={9} /> : <UserIcon size={9} />}
                    {m.role === 'admin' ? 'Admin' : t('Agente', 'Agent')}
                  </span>
                  {m.id === myId && <span className="text-[10px] text-ink-4">{t('(você)', '(you)')}</span>}
                </div>
                <p className="text-[11px] text-ink-4 mt-0.5">@{m.username}</p>
                {m.role !== 'admin' && (
                  <p className="text-[10px] text-ink-4 mt-1">
                    {t('Módulos', 'Modules')}: {m.allowed_modules === null
                      ? t('todos da conta', 'all in the account')
                      : (m.allowed_modules.length
                          ? m.allowed_modules.map((k) => MODULES.find((x) => x.key === k)?.label || k).join(', ')
                          : t('nenhum', 'none'))}
                  </p>
                )}
              </div>
              <div className="flex gap-2 shrink-0">
                {m.role !== 'admin' && (
                  <button
                    onClick={() => openModules(m)}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-white/[0.04] border border-white/[0.1] text-ink-2 rounded-lg text-xs font-semibold hover:bg-white/[0.08] transition-colors"
                  >
                    <Shield size={12} />
                    {t('Módulos', 'Modules')}
                  </button>
                )}
                {isAgency && m.role !== 'admin' && (
                  <button
                    onClick={() => openAssign(m)}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-600/15 border border-indigo-500/30 text-indigo-300 rounded-lg text-xs font-semibold hover:bg-indigo-600/25 transition-colors"
                  >
                    <Building2 size={12} />
                    {t('Empresas', 'Companies')}
                  </button>
                )}
                {m.id !== myId && (
                  <button
                    onClick={() => handleDelete(m.id)}
                    title={t('Remover', 'Remove')}
                    className="p-1.5 bg-red-900/20 text-red-400 rounded-lg hover:bg-red-900/40 transition-colors"
                  >
                    <Trash2 size={13} />
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/70 backdrop-blur-sm px-4">
          <div className="bg-card border border-white/[0.08] rounded-2xl p-6 w-full max-w-md">
            <div className="flex items-center justify-between mb-5">
              <h3 className="text-base font-semibold text-white">{t('Novo Membro', 'New Member')}</h3>
              <button onClick={() => setShowCreate(false)} className="text-ink-5 hover:text-ink-3"><X size={18} /></button>
            </div>

            <form onSubmit={handleCreate} className="space-y-4">
              {createError && <div className="bg-red-900/20 border border-red-500/20 text-red-400 text-xs rounded-lg px-4 py-3">{createError}</div>}

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Usuário / login *', 'Username / login *')}</label>
                <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder={t('ex: maria@empresa.com', 'e.g. mary@company.com')} className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:border-indigo-500 focus:outline-none placeholder-ink-5" />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Senha *', 'Password *')}</label>
                <div className="relative">
                  <input type={showPwd ? 'text' : 'password'} value={password} onChange={(e) => setPassword(e.target.value)} placeholder={t('Mínimo 6 caracteres', 'Minimum 6 characters')} className="w-full px-4 py-2.5 pr-10 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:border-indigo-500 focus:outline-none placeholder-ink-5" />
                  <button type="button" onClick={() => setShowPwd(!showPwd)} className="absolute right-3 top-1/2 -translate-y-1/2 text-ink-5 hover:text-ink-3">
                    {showPwd ? <EyeOff size={14} /> : <Eye size={14} />}
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Nome completo (opcional)', 'Full name (optional)')}</label>
                <input value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder={t('Ex: Maria Silva', 'E.g. Mary Smith')} className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:border-indigo-500 focus:outline-none placeholder-ink-5" />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Função', 'Role')}</label>
                <div className="grid grid-cols-2 gap-2">
                  {[
                    { id: 'agent', label: t('Agente', 'Agent'), desc: t('Atende conversas', 'Handles conversations') },
                    { id: 'admin', label: 'Admin', desc: t('Acesso total', 'Full access') },
                  ].map((r) => (
                    <button
                      type="button"
                      key={r.id}
                      onClick={() => setRole(r.id)}
                      className={`px-3 py-2 rounded-lg border text-left transition-colors ${
                        role === r.id ? 'bg-indigo-600/15 border-indigo-500/40' : 'bg-field border-white/[0.08] hover:border-white/[0.16]'
                      }`}
                    >
                      <p className={`text-sm font-medium ${role === r.id ? 'text-indigo-300' : 'text-ink-2'}`}>{r.label}</p>
                      <p className="text-[10px] text-ink-4">{r.desc}</p>
                    </button>
                  ))}
                </div>
              </div>

              {role === 'agent' && (
                <div>
                  <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Módulos que este agente acessa', 'Modules this agent can access')}</label>
                  <label className="flex items-center gap-2 px-3 py-2 rounded-lg border border-white/[0.08] bg-field cursor-pointer mb-1.5">
                    <input type="checkbox" checked={createAllModules} onChange={() => setCreateAllModules(!createAllModules)} className="accent-indigo-600" />
                    <span className="text-sm text-ink-2">{t('Todos os módulos da conta', 'All modules in the account')}</span>
                  </label>
                  {!createAllModules && (
                    <div className="grid grid-cols-2 gap-1.5">
                      {availableModules.map((m) => {
                        const on = createModules.has(m.key)
                        return (
                          <label key={m.key} className={`flex items-center gap-2 px-3 py-2 rounded-lg border cursor-pointer transition-colors ${on ? 'bg-indigo-600/10 border-indigo-500/40' : 'bg-field border-white/[0.06] hover:border-white/[0.14]'}`}>
                            <input type="checkbox" checked={on} onChange={() => toggleCreateModule(m.key)} className="accent-indigo-600" />
                            <span className={`text-xs ${on ? 'text-ink' : 'text-ink-3'}`}>{m.label}</span>
                          </label>
                        )
                      })}
                    </div>
                  )}
                </div>
              )}

              {isAgency && role === 'agent' && clients.length > 0 && (
                <div>
                  <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Empresas que este membro vê (opcional)', 'Companies this member can see (optional)')}</label>
                  <div className="grid grid-cols-2 gap-1.5 max-h-32 overflow-y-auto">
                    {clients.map((c) => {
                      const on = createClientIds.has(c.id)
                      return (
                        <label key={c.id} className={`flex items-center gap-2 px-3 py-2 rounded-lg border cursor-pointer transition-colors ${on ? 'bg-indigo-600/10 border-indigo-500/40' : 'bg-field border-white/[0.06] hover:border-white/[0.14]'}`}>
                          <input type="checkbox" checked={on} onChange={() => toggleCreateClient(c.id)} className="accent-indigo-600" />
                          <span className={`text-xs truncate ${on ? 'text-ink' : 'text-ink-3'}`}>{c.brand_name}</span>
                        </label>
                      )
                    })}
                  </div>
                </div>
              )}

              <div className="flex gap-3 pt-1">
                <button type="button" onClick={() => setShowCreate(false)} className="flex-1 py-2.5 border border-white/[0.08] text-ink-4 hover:text-white text-sm font-medium rounded-lg transition-colors">{t('Cancelar', 'Cancel')}</button>
                <button type="submit" disabled={creating} className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg transition-colors">
                  {creating ? t('Criando…', 'Creating…') : t('Criar Membro', 'Create Member')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: atribuir empresas ao membro */}
      {assignMember && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/70 backdrop-blur-sm px-4">
          <div className="bg-card border border-white/[0.08] rounded-2xl p-6 w-full max-w-md max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-1">
              <h3 className="text-base font-semibold text-white">{t('Empresas de', 'Companies for')} {assignMember.full_name || assignMember.username}</h3>
              <button onClick={() => setAssignMember(null)} className="text-ink-5 hover:text-ink-3"><X size={18} /></button>
            </div>
            <p className="text-xs text-ink-4 mb-4">
              {t('Este membro só vai ver e acessar as empresas marcadas abaixo.', 'This member will only see and access the companies checked below.')}
            </p>

            {clients.length === 0 ? (
              <p className="text-ink-4 text-sm text-center py-6">{t('Nenhuma empresa cadastrada ainda.', 'No companies yet.')}</p>
            ) : (
              <div className="space-y-1.5 mb-5">
                {clients.map((c) => {
                  const checked = assignedIds.has(c.id)
                  return (
                    <label
                      key={c.id}
                      className={`flex items-center gap-3 px-3 py-2.5 rounded-lg border cursor-pointer transition-colors ${
                        checked
                          ? 'bg-indigo-600/10 border-indigo-500/40'
                          : 'bg-field border-white/[0.06] hover:border-white/[0.14]'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleAssign(c.id)}
                        className="accent-indigo-600"
                      />
                      <div className="w-7 h-7 rounded-lg bg-white/[0.05] flex items-center justify-center text-[10px] font-bold text-ink-3">
                        {c.brand_name.charAt(0).toUpperCase()}
                      </div>
                      <span className={`text-sm ${checked ? 'text-ink' : 'text-ink-3'}`}>{c.brand_name}</span>
                    </label>
                  )
                })}
              </div>
            )}

            <div className="flex gap-3">
              <button onClick={() => setAssignMember(null)} className="flex-1 py-2.5 border border-white/[0.08] text-ink-4 hover:text-white text-sm font-medium rounded-lg transition-colors">
                {t('Cancelar', 'Cancel')}
              </button>
              <button
                onClick={saveAssignments}
                disabled={savingAssign}
                className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg transition-colors"
              >
                {savingAssign ? t('Salvando…', 'Saving…') : `${t('Salvar', 'Save')} (${assignedIds.size})`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal: módulos que o membro pode acessar */}
      {modulesMember && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/70 backdrop-blur-sm px-4">
          <div className="bg-card border border-white/[0.08] rounded-2xl p-6 w-full max-w-md">
            <div className="flex items-center justify-between mb-1">
              <h3 className="text-base font-semibold text-white">{t('Módulos de', 'Modules for')} {modulesMember.full_name || modulesMember.username}</h3>
              <button onClick={() => setModulesMember(null)} className="text-ink-5 hover:text-ink-3"><X size={18} /></button>
            </div>
            <p className="text-xs text-ink-4 mb-4">{t('Escolha o que este agente pode acessar. (Módulos bloqueados pela agência não aparecem.)', 'Choose what this agent can access. (Modules blocked by the agency are not shown.)')}</p>

            <label className="flex items-center gap-2 px-3 py-2.5 rounded-lg border border-white/[0.08] bg-field cursor-pointer mb-2">
              <input type="checkbox" checked={moduleAll} onChange={() => setModuleAll(!moduleAll)} className="accent-indigo-600" />
              <span className="text-sm text-ink-2">{t('Todos os módulos da conta', 'All modules in the account')}</span>
            </label>

            {!moduleAll && (
              <div className="space-y-1.5 mb-5">
                {availableModules.map((m) => {
                  const on = moduleDraft.has(m.key)
                  return (
                    <label key={m.key} className={`flex items-center gap-3 px-3 py-2.5 rounded-lg border cursor-pointer transition-colors ${on ? 'bg-indigo-600/10 border-indigo-500/40' : 'bg-field border-white/[0.06] hover:border-white/[0.14]'}`}>
                      <input type="checkbox" checked={on} onChange={() => toggleModuleDraft(m.key)} className="accent-indigo-600" />
                      <span className={`text-sm ${on ? 'text-ink' : 'text-ink-3'}`}>{m.label}</span>
                    </label>
                  )
                })}
              </div>
            )}

            <div className="flex gap-3 mt-4">
              <button onClick={() => setModulesMember(null)} className="flex-1 py-2.5 border border-white/[0.08] text-ink-4 hover:text-white text-sm font-medium rounded-lg transition-colors">{t('Cancelar', 'Cancel')}</button>
              <button onClick={saveMemberModules} disabled={savingModules} className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg transition-colors">
                {savingModules ? t('Salvando…', 'Saving…') : t('Salvar', 'Save')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
