import { useState, useEffect } from 'react'
import {
  Building2, Plus, ExternalLink, Trash2, Users, TrendingUp,
  CheckCircle, Wifi, WifiOff, X, Eye, EyeOff,
  BarChart3, Blocks, MailCheck, MailWarning, Copy, Check, Loader2, Clock3,
} from 'lucide-react'
import api, { apiError } from '../services/api'
import { useI18n } from '../i18n'
import HelpLink from '../components/HelpLink'
import { type Plan } from './Pricing'
import { makeFormat } from '../utils/format'
import { usePaymentPoll } from '../utils/payment'

interface Client {
  id: string
  brand_name: string
  username: string
  full_name: string | null
  is_active: boolean
  plan: string
  plan_type: string
  email: string | null
  email_verified: boolean
  blocked_modules: string[]
  created_at: string
  sub_plan?: string | null
  sub_plan_name?: string | null
  billing_status?: string | null
  paid_until?: string | null
  whatsapp_number?: string | null
  whatsapp_status?: string | null
}

interface SubPlansInfo {
  plans: Plan[]
  pay_first: boolean
  payments_ready: boolean
  needs_billing_info: boolean
}

interface SubOrder {
  id: string
  status: 'pending' | 'paid' | 'canceled' | 'failed'
  brand_name: string
  plan_name: string
  value: number | null
  account_id: string | null
  error: string | null
  invoice_url: string | null
  due_date: string | null
  pix_payload: string | null
  pix_image: string | null
}

// Módulos que a agência pode bloquear por cliente (espelha o backend)
const MODULES: { key: string; label: [string, string]; desc: [string, string] }[] = [
  { key: 'whatsapp', label: ['WhatsApp', 'WhatsApp'], desc: ['Atendimento, templates, follow-ups e disparos', 'Customer service, templates, follow-ups and broadcasts'] },
  { key: 'instagram', label: ['Instagram', 'Instagram'], desc: ['Publicar, automação e Direct', 'Publishing, automation and Direct'] },
  { key: 'ads', label: ['Meta Ads', 'Meta Ads'], desc: ['Campanhas, anúncios e métricas', 'Campaigns, ads and metrics'] },
  { key: 'ia', label: ['Assistente de IA', 'AI Assistant'], desc: ['Gemini + base de conhecimento (RAG)', 'Gemini + knowledge base (RAG)'] },
]

interface AgencyStat {
  id: string
  brand_name: string
  is_active: boolean
  leads: number
  converted: number
  conversion_rate: number
  new_leads_7d: number
  instagram_connected: boolean
}

interface AgencyDashboard {
  total_clients: number
  active_clients: number
  total_leads: number
  total_converted: number
  overall_conversion_rate: number
  new_leads_7d: number
  clients: AgencyStat[]
}

const planLabel: Record<string, [string, string]> = {
  free: ['Grátis', 'Free'],
  starter: ['Iniciante', 'Starter'],
  pro: ['Profissional', 'Professional'],
  premium: ['Premium', 'Premium'],
}

const planColor: Record<string, string> = {
  free:    'text-ink-4 bg-white/[0.03] border-white/[0.04]',
  starter: 'text-blue-400 bg-blue-900/20 border-blue-500/20',
  pro:     'text-purple-400 bg-purple-900/20 border-purple-500/20',
  premium: 'text-amber-400 bg-amber-900/20 border-amber-500/20',
}

function MetricCard({ icon: Icon, iconColor, value, label, sub }: {
  icon: React.ElementType; iconColor: string; value: string | number; label: string; sub?: string
}) {
  return (
    <div className="bg-card border border-white/[0.06] rounded-xl p-4 hover:border-white/[0.1] transition-colors">
      <div className={`w-8 h-8 rounded-lg flex items-center justify-center mb-3 ${iconColor}`}>
        <Icon size={15} strokeWidth={1.75} />
      </div>
      <p className="text-xl font-semibold text-ink leading-none mb-1">{value}</p>
      <p className="text-xs text-ink-4">{label}</p>
      {sub && <p className="text-[10px] text-ink-5 mt-0.5">{sub}</p>}
    </div>
  )
}

export default function Clients() {
  const { t, locale } = useI18n()
  const fmt = makeFormat(locale, 'BRL')
  const [subPlans, setSubPlans] = useState<SubPlansInfo | null>(null)
  const [createPlan, setCreatePlan] = useState('')
  const [billingName, setBillingName] = useState('')
  const [billingDoc, setBillingDoc] = useState('')
  const [orders, setOrders] = useState<SubOrder[]>([])
  const [order, setOrder] = useState<SubOrder | null>(null)
  const [copied, setCopied] = useState(false)
  const [clients, setClients] = useState<Client[]>([])
  const [agencyStats, setAgencyStats] = useState<AgencyDashboard | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  // modal criar
  const [showCreate, setShowCreate] = useState(false)
  const [createName, setCreateName] = useState('')
  const [createUsername, setCreateUsername] = useState('')
  const [createPassword, setCreatePassword] = useState('')
  const [createFullName, setCreateFullName] = useState('')
  const [createEmail, setCreateEmail] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')

  // modal módulos (bloquear/liberar por cliente)
  const [modulesOf, setModulesOf] = useState<Client | null>(null)
  const [blockedDraft, setBlockedDraft] = useState<string[]>([])
  const [savingModules, setSavingModules] = useState(false)

  useEffect(() => { loadData() }, [])

  async function loadData() {
    setLoading(true)
    try {
      const [clientsRes, statsRes, plansRes, ordersRes] = await Promise.allSettled([
        api.get('/auth/clients'),
        api.get('/dashboard/agency'),
        api.get<SubPlansInfo>('/auth/clients/plans'),
        api.get<SubOrder[]>('/auth/clients/orders'),
      ])
      if (clientsRes.status === 'fulfilled') setClients(clientsRes.value.data)
      if (statsRes.status === 'fulfilled') setAgencyStats(statsRes.value.data)
      if (plansRes.status === 'fulfilled') setSubPlans(plansRes.value.data)
      if (ordersRes.status === 'fulfilled') setOrders(ordersRes.value.data)
    } catch {
      setError(t('Erro ao carregar dados.', 'Failed to load data.'))
    } finally {
      setLoading(false)
    }
  }

  async function handleCreate(e: React.SyntheticEvent) {
    e.preventDefault()
    setCreateError('')
    if (!createName.trim() || !createUsername.trim() || !createPassword.trim() || !createEmail.trim()) {
      setCreateError(t('Preencha todos os campos obrigatórios.', 'Fill in all required fields.'))
      return
    }
    if (!createEmail.includes('@')) {
      setCreateError(t('Informe um e-mail válido — o dono recebe o link de verificação nele.', 'Enter a valid email — the owner receives the verification link there.'))
      return
    }
    if (payFirst && !createPlan) {
      setCreateError(t('Escolha o plano da subconta.', 'Choose the sub-account plan.'))
      return
    }
    setCreating(true)
    try {
      const { data } = await api.post<{ status: string; order?: SubOrder }>('/auth/clients', {
        brand_name: createName.trim(),
        username: createUsername.trim(),
        password: createPassword,
        full_name: createFullName.trim() || null,
        email: createEmail.trim(),
        plan: createPlan || null,
        billing_name: billingName.trim() || null,
        billing_document: billingDoc.trim() || null,
      })
      setCreateName('')
      setCreateUsername('')
      setCreatePassword('')
      setCreateFullName('')
      setCreateEmail('')
      if (data.status === 'pending_payment' && data.order) {
        setOrder(data.order)
      } else {
        setShowCreate(false)
      }
      await loadData()
    } catch (err: any) {
      setCreateError(apiError(err, t('Erro ao criar cliente.', 'Failed to create client.')))
    } finally {
      setCreating(false)
    }
  }

  function openModules(client: Client) {
    setModulesOf(client)
    setBlockedDraft([...(client.blocked_modules || [])])
  }

  async function saveModules() {
    if (!modulesOf) return
    setSavingModules(true)
    try {
      await api.put(`/auth/clients/${modulesOf.id}/modules`, { blocked_modules: blockedDraft })
      setModulesOf(null)
      await loadData()
    } catch (err: any) {
      setError(apiError(err, t('Erro ao salvar os módulos.', 'Failed to save modules.')))
    } finally {
      setSavingModules(false)
    }
  }

  async function handleImpersonate(clientId: string) {
    try {
      // Preserve the agency session so the account switcher can return to it.
      localStorage.setItem('agency_access_token', localStorage.getItem('access_token') || '')
      localStorage.setItem('agency_refresh_token', localStorage.getItem('refresh_token') || '')
      localStorage.setItem('agency_tenant_id', localStorage.getItem('tenant_id') || '')
      localStorage.setItem('agency_user_id', localStorage.getItem('user_id') || '')

      const { data } = await api.post(`/auth/clients/${clientId}/impersonate`)
      localStorage.setItem('access_token', data.access_token)
      localStorage.setItem('refresh_token', data.refresh_token)
      localStorage.setItem('user_id', data.user_id)
      localStorage.setItem('tenant_id', data.tenant_id)
      localStorage.setItem('impersonating', 'true')
      localStorage.setItem('impersonating_name', data.client_brand_name)
      // Full reload so every screen refetches with the client's tenant.
      window.location.href = '/app'
    } catch {
      alert(t('Erro ao acessar conta do cliente.', 'Failed to access the client account.'))
    }
  }

  const payFirst = !!subPlans?.pay_first

  /** Resumo curto do plano de subconta: usuários, IA, posts e módulos. */
  function planSummary(p: Plan): string {
    const parts: string[] = []
    const users = p.limits.users
    parts.push(users == null ? t('usuários ilimitados', 'unlimited users') : users === 1 ? t('1 usuário', '1 user') : t(`${users} usuários`, `${users} users`))
    if (p.modules.includes('ia') && p.ai_conversations != null) parts.push(t(`IA: ${fmt.int(p.ai_conversations)} atendimentos/mês`, `AI: ${fmt.int(p.ai_conversations)} conversations/mo`))
    if (p.modules.includes('instagram') && p.limits.scheduled_posts != null) parts.push(t(`${p.limits.scheduled_posts} posts agendados`, `${p.limits.scheduled_posts} scheduled posts`))
    const names: Record<string, string> = { whatsapp: 'WhatsApp', instagram: 'Instagram', ads: t('Anúncios', 'Ads') }
    parts.push(p.modules.filter((m) => names[m]).map((m) => names[m]).join(', '))
    return parts.join(' · ')
  }

  function openCreate() {
    setOrder(null)
    setCreateError('')
    setCreatePlan(subPlans?.plans.find((p) => p.highlight)?.code ?? subPlans?.plans[0]?.code ?? '')
    setShowCreate(true)
  }

  function closeCreate() {
    setShowCreate(false)
    setOrder(null)
  }

  async function openOrder(id: string) {
    try {
      const { data } = await api.get<SubOrder>(`/auth/clients/orders/${id}`)
      setOrder(data)
      setShowCreate(true)
      if (data.status !== 'pending') await loadData()
    } catch (err: any) {
      setError(apiError(err, t('Erro ao abrir o pedido.', 'Failed to open the order.')))
    }
  }

  async function cancelOrder(id: string) {
    if (!confirm(t('Cancelar este pedido? A cobrança no Asaas também é cancelada.', 'Cancel this order? The Asaas charge is canceled too.'))) return
    try {
      await api.delete(`/auth/clients/orders/${id}`)
      await loadData()
    } catch (err: any) {
      setError(apiError(err, t('Erro ao cancelar o pedido.', 'Failed to cancel the order.')))
    }
  }

  // Enquanto o pagamento não chega, confere a cada 15 s e ao voltar para a aba; pago, a subconta aparece na lista.
  usePaymentPoll(async () => {
    if (!order) return
    try {
      const { data } = await api.get<SubOrder>(`/auth/clients/orders/${order.id}`)
      setOrder((prev) => (prev && prev.id === data.id ? { ...prev, ...data, pix_image: data.pix_image ?? prev.pix_image, pix_payload: data.pix_payload ?? prev.pix_payload } : prev))
      if (data.status !== 'pending') await loadData()
    } catch { /* tenta de novo no próximo ciclo */ }
  }, order?.status === 'pending')

  async function handleDelete(clientId: string) {
    if (!confirm(t('Desativar este cliente? Se ele tem plano de subconta, a cobrança mensal dele também é cancelada.', 'Deactivate this client? If it has a sub-account plan, its monthly charge is canceled too.'))) return
    try {
      await api.delete(`/auth/clients/${clientId}`)
      await loadData()
    } catch {
      alert(t('Erro ao remover cliente.', 'Failed to remove client.'))
    }
  }

  const getClientStat = (clientId: string): AgencyStat | undefined =>
    agencyStats?.clients.find((c) => c.id === clientId)

  return (
    <div className="max-w-5xl mx-auto">
      {/* Header */}
      <div className="flex flex-wrap lg:flex-nowrap items-start justify-between max-lg:gap-3 mb-6">
        <div>
          <h1 className="text-xl font-semibold text-ink flex items-center gap-2">
            <Building2 size={20} className="text-indigo-400" />
            {t('Meus Clientes', 'My Clients')}
          </h1>
          <p className="text-ink-4 text-sm mt-0.5">
            {t('Gerencie as contas dos seus clientes como agência.', "Manage your clients' accounts as an agency.")}
          </p>
          <HelpLink section="agencias" className="mt-1" />
        </div>
        <button
          onClick={openCreate}
          className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-lg transition-colors"
        >
          <Plus size={15} />
          {t('Novo Cliente', 'New Client')}
        </button>
      </div>

      {error && (
        <div className="mb-5 bg-red-900/20 border border-red-500/20 text-red-400 text-sm rounded-lg px-4 py-3">{error}</div>
      )}

      {/* Agency metrics */}
      {agencyStats && (
        <div className="mb-6">
          <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-5 mb-3 flex items-center gap-2">
            <BarChart3 size={11} />
            {t('Visão geral da agência', 'Agency overview')}
            <span className="flex-1 h-px bg-white/[0.05]" />
          </p>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <MetricCard
              icon={Building2}
              iconColor="bg-indigo-500/10 text-indigo-400"
              value={agencyStats.total_clients}
              label={t('Total de clientes', 'Total clients')}
              sub={`${agencyStats.active_clients} ${t('ativos', 'active')}`}
            />
            <MetricCard
              icon={Users}
              iconColor="bg-blue-500/10 text-blue-400"
              value={agencyStats.total_leads}
              label={t('Total de leads', 'Total leads')}
              sub={`+${agencyStats.new_leads_7d} ${t('esta semana', 'this week')}`}
            />
            <MetricCard
              icon={CheckCircle}
              iconColor="bg-green-500/10 text-green-400"
              value={agencyStats.total_converted}
              label={t('Leads convertidos', 'Converted leads')}
              sub={t('em todos os clientes', 'across all clients')}
            />
            <MetricCard
              icon={TrendingUp}
              iconColor="bg-purple-500/10 text-purple-400"
              value={`${agencyStats.overall_conversion_rate}%`}
              label={t('Taxa de conversão', 'Conversion rate')}
              sub={t('conversão global', 'overall conversion')}
            />
          </div>
        </div>
      )}

      {orders.length > 0 && (
        <div className="mb-6 space-y-2">
          <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-5 flex items-center gap-2">
            <Clock3 size={11} /> {t('Subcontas aguardando pagamento', 'Sub-accounts awaiting payment')}
            <span className="flex-1 h-px bg-white/[0.05]" />
          </p>
          {orders.map((o) => (
            <div key={o.id} className="bg-card rounded-xl border border-amber-500/20 p-4 flex flex-wrap items-center gap-3">
              <div className="flex-1 min-w-0">
                <p className="text-sm font-semibold text-ink">{o.brand_name}</p>
                <p className="text-xs text-ink-4">
                  {o.plan_name}{o.value != null && ` · ${fmt.money(o.value)}/${t('mês', 'mo')}`}
                  {' · '}
                  {o.status === 'failed'
                    ? <span className="text-red-300">{o.error}</span>
                    : <span className="text-amber-300">{t('a subconta é criada quando o pagamento for confirmado', 'the sub-account is created once payment is confirmed')}</span>}
                </p>
              </div>
              {o.status === 'pending' && (
                <>
                  <button onClick={() => openOrder(o.id)} className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold">
                    {t('Ver pagamento', 'View payment')}
                  </button>
                  <button onClick={() => cancelOrder(o.id)} className="px-3 py-1.5 border border-white/[0.08] text-ink-4 hover:text-red-300 rounded-lg text-xs">
                    {t('Cancelar pedido', 'Cancel order')}
                  </button>
                </>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Client list */}
      {loading ? (
        <div className="space-y-3">
          {[...Array(3)].map((_, i) => (
            <div key={i} className="bg-card rounded-xl border border-white/[0.06] p-5 animate-pulse">
              <div className="flex items-center gap-4">
                <div className="w-10 h-10 rounded-xl bg-white/[0.04]" />
                <div className="flex-1 space-y-2">
                  <div className="h-3.5 bg-white/[0.04] rounded w-40" />
                  <div className="h-2.5 bg-white/[0.03] rounded w-24" />
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : clients.length === 0 ? (
        <div className="bg-card rounded-xl border border-white/[0.06] p-16 text-center">
          <div className="w-14 h-14 rounded-2xl bg-indigo-500/10 flex items-center justify-center mx-auto mb-4">
            <Building2 size={24} className="text-indigo-400" />
          </div>
          <h3 className="text-base font-semibold text-ink mb-2">{t('Nenhum cliente ainda', 'No clients yet')}</h3>
          <p className="text-ink-5 text-sm max-w-sm mx-auto mb-5">
            {t('Crie contas para seus clientes e gerencie tudo em um só lugar.', 'Create accounts for your clients and manage everything in one place.')}
          </p>
          <button
            onClick={openCreate}
            className="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-lg transition-colors"
          >
            {t('Criar primeiro cliente', 'Create first client')}
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          {clients.map((client) => {
            const stat = getClientStat(client.id)
            return (
              <div
                key={client.id}
                className="bg-card rounded-xl border border-white/[0.06] p-5 hover:border-white/[0.1] transition-colors"
              >
                <div className="flex items-center gap-4">
                  {/* Avatar */}
                  <div className="w-10 h-10 rounded-xl bg-indigo-500/10 flex items-center justify-center text-sm font-bold text-indigo-400 shrink-0">
                    {client.brand_name.charAt(0).toUpperCase()}
                  </div>

                  {/* Info */}
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-ink font-semibold text-sm">{client.brand_name}</h3>
                      <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${
                        client.is_active
                          ? 'bg-green-900/20 text-green-400 border-green-500/20'
                          : 'bg-red-900/20 text-red-400 border-red-500/20'
                      }`}>
                        {client.is_active ? t('Ativo', 'Active') : t('Inativo', 'Inactive')}
                      </span>
                      {client.sub_plan_name ? (
                        <span title={client.paid_until ? t(`Pago até ${new Date(client.paid_until).toLocaleDateString(locale)}`, `Paid until ${new Date(client.paid_until).toLocaleDateString(locale)}`) : undefined}
                          className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${client.billing_status === 'active' ? 'bg-violet-900/20 text-violet-300 border-violet-500/20' : 'bg-red-900/20 text-red-300 border-red-500/20'}`}>
                          {client.sub_plan_name}{client.billing_status && client.billing_status !== 'active' && ` · ${client.billing_status === 'past_due' ? t('pagamento atrasado', 'payment overdue') : client.billing_status === 'canceled' ? t('cancelada', 'canceled') : t('sem pagamento', 'unpaid')}`}
                        </span>
                      ) : (
                        <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${planColor[client.plan] ?? planColor.free}`}>
                          {planLabel[client.plan] ? t(...planLabel[client.plan]) : client.plan}
                        </span>
                      )}
                      {client.plan_type === 'dependente' && (
                        <span className="text-[10px] font-medium px-1.5 py-0.5 rounded border bg-indigo-900/20 text-indigo-300 border-indigo-500/20">
                          {t('Dependente', 'Client business')}
                        </span>
                      )}
                      {client.email && (
                        client.email_verified ? (
                          <span title={`${client.email} — ${t('verificado', 'verified')}`} className="text-[10px] font-medium px-1.5 py-0.5 rounded border bg-green-900/20 text-green-400 border-green-500/20 flex items-center gap-1">
                            <MailCheck size={10} /> {t('verificado', 'verified')}
                          </span>
                        ) : (
                          <span title={t(`Aguardando o dono confirmar ${client.email}`, `Waiting for the owner to confirm ${client.email}`)} className="text-[10px] font-medium px-1.5 py-0.5 rounded border bg-amber-900/20 text-amber-400 border-amber-500/20 flex items-center gap-1">
                            <MailWarning size={10} /> {t('e-mail pendente', 'email pending')}
                          </span>
                        )
                      )}
                      {client.whatsapp_number ? (
                        <span title={t('Número de WhatsApp desta empresa (cada empresa usa 1)', 'WhatsApp number of this business (each business uses 1)')}
                          className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${client.whatsapp_status === 'active' ? 'bg-emerald-900/20 text-emerald-300 border-emerald-500/20' : 'bg-red-900/20 text-red-300 border-red-500/20'}`}>
                          WhatsApp {client.whatsapp_number}{client.whatsapp_status && client.whatsapp_status !== 'active' && ` · ${client.whatsapp_status === 'expired' ? t('expirado', 'expired') : client.whatsapp_status === 'needs_reauth' ? t('reconectar', 'reconnect') : t('desconectado', 'disconnected')}`}
                        </span>
                      ) : (
                        <span title={t('Use Acessar nesta empresa e conecte o número em Conexões', 'Use Open on this business and connect the number in Connections')}
                          className="text-[10px] font-medium px-1.5 py-0.5 rounded border bg-white/[0.03] text-ink-5 border-white/[0.08]">
                          {t('WhatsApp: sem número', 'WhatsApp: no number')}
                        </span>
                      )}
                      {(client.blocked_modules?.length ?? 0) > 0 && (
                        <span className="text-[10px] font-medium px-1.5 py-0.5 rounded border bg-red-900/20 text-red-400 border-red-500/20">
                          {client.blocked_modules.length} {t('módulo(s) off', 'module(s) off')}
                        </span>
                      )}
                    </div>
                    <p className="text-ink-4 text-xs mt-0.5">@{client.username}</p>
                  </div>

                  {/* Stats from agency dashboard */}
                  {stat && (
                    <div className="hidden md:flex items-center gap-5 mr-4">
                      <div className="text-center">
                        <p className="text-sm font-semibold text-ink leading-none">{stat.leads}</p>
                        <p className="text-[10px] text-ink-5 mt-0.5">{t('leads', 'leads')}</p>
                      </div>
                      <div className="text-center">
                        <p className="text-sm font-semibold text-green-400 leading-none">{stat.conversion_rate}%</p>
                        <p className="text-[10px] text-ink-5 mt-0.5">{t('conversão', 'conversion')}</p>
                      </div>
                      <div className="text-center">
                        <p className="text-[10px] text-ink-5">Instagram</p>
                        {stat.instagram_connected
                          ? <Wifi size={12} className="text-green-400 mx-auto mt-0.5" />
                          : <WifiOff size={12} className="text-ink-5 mx-auto mt-0.5" />
                        }
                      </div>
                      {stat.new_leads_7d > 0 && (
                        <div className="text-center">
                          <p className="text-sm font-semibold text-blue-400 leading-none">+{stat.new_leads_7d}</p>
                          <p className="text-[10px] text-ink-5 mt-0.5">{t('7 dias', '7 days')}</p>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Actions */}
                  <div className="flex gap-2 shrink-0">
                    <button
                      onClick={() => openModules(client)}
                      title={t('Bloquear/liberar módulos deste cliente', "Block/allow this client's modules")}
                      className="flex items-center gap-1.5 px-3 py-1.5 bg-white/[0.04] hover:bg-white/[0.08] text-ink-3 hover:text-white rounded-lg text-xs font-semibold transition-colors"
                    >
                      <Blocks size={12} />
                      {t('Módulos', 'Modules')}
                    </button>
                    <button
                      onClick={() => handleImpersonate(client.id)}
                      className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold transition-colors"
                    >
                      <ExternalLink size={12} />
                      {t('Acessar', 'Open')}
                    </button>
                    <button
                      onClick={() => handleDelete(client.id)}
                      title={t('Desativar', 'Deactivate')}
                      className="p-1.5 bg-red-900/20 text-red-400 rounded-lg hover:bg-red-900/40 transition-colors"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>

                {/* Mobile stats */}
                {stat && (
                  <div className="flex md:hidden items-center gap-4 mt-3 pt-3 border-t border-white/[0.04]">
                    <span className="text-xs text-ink-4">{stat.leads} leads</span>
                    <span className="text-xs text-green-400">{stat.conversion_rate}% {t('conversão', 'conversion')}</span>
                    {stat.instagram_connected
                      ? <span className="text-xs text-green-400 flex items-center gap-1"><Wifi size={10} /> Instagram</span>
                      : <span className="text-xs text-ink-5 flex items-center gap-1"><WifiOff size={10} /> {t('Sem Instagram', 'No Instagram')}</span>
                    }
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* Create modal */}
      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/70 backdrop-blur-sm px-4">
          <div className="bg-card border border-white/[0.08] rounded-2xl p-7 w-full max-w-md max-h-[92vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-5">
              <div>
                <h3 className="text-base font-semibold text-white">{order ? t('Pagamento da subconta', 'Sub-account payment') : t('Novo Cliente', 'New Client')}</h3>
                <p className="text-xs text-ink-4 mt-0.5">
                  {order ? `${order.brand_name} · ${order.plan_name}`
                    : payFirst ? t('Escolha o plano e preencha os dados. A subconta é criada assim que o pagamento for confirmado.', 'Choose the plan and fill in the details. The sub-account is created once payment is confirmed.')
                    : t('Crie uma subconta para seu cliente.', 'Create a sub-account for your client.')}
                </p>
              </div>
              <button onClick={closeCreate} className="text-ink-5 hover:text-ink-3 transition-colors">
                <X size={18} />
              </button>
            </div>

            {order ? (
              order.status === 'paid' ? (
                <div className="text-center py-6 space-y-3">
                  <CheckCircle size={36} className="text-emerald-400 mx-auto" />
                  <p className="text-sm font-semibold text-white">{t('Pagamento confirmado. A subconta foi criada!', 'Payment confirmed. The sub-account was created!')}</p>
                  <p className="text-xs text-ink-4">{t('O dono recebeu o e-mail para confirmar o acesso.', 'The owner got the email to confirm access.')}</p>
                  <button onClick={closeCreate} className="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-lg">{t('Fechar', 'Close')}</button>
                </div>
              ) : order.status === 'pending' ? (
                <div className="space-y-4">
                  <div className="flex flex-col sm:flex-row gap-4 items-start bg-black/20 rounded-xl p-4">
                    {order.pix_image && <img src={`data:image/png;base64,${order.pix_image}`} alt="QR Code Pix" className="w-36 h-36 rounded-lg bg-white p-1.5 shrink-0" />}
                    <div className="text-sm text-ink-2 space-y-2">
                      {order.value != null && <p className="font-semibold text-white">{t(`${fmt.money(order.value)} por mês`, `${fmt.money(order.value)} per month`)}</p>}
                      {order.pix_payload && (
                        <button onClick={async () => { await navigator.clipboard.writeText(order.pix_payload!); setCopied(true); window.setTimeout(() => setCopied(false), 2000) }}
                          className="flex items-center gap-1.5 px-3 py-1.5 border border-white/[0.12] rounded-lg text-xs hover:text-white">
                          {copied ? <Check size={13} className="text-emerald-400" /> : <Copy size={13} />}{copied ? t('Copiado', 'Copied') : t('Copiar Pix copia e cola', 'Copy Pix code')}
                        </button>
                      )}
                      {order.invoice_url && (
                        <a href={order.invoice_url} target="_blank" rel="noreferrer" className="block text-xs text-violet-300 underline">
                          {t('Pagar com cartão ou boleto', 'Pay by card or bank slip')}
                        </a>
                      )}
                    </div>
                  </div>
                  <p className="flex items-start gap-1.5 text-[11px] text-ink-4">
                    <Loader2 size={11} className="animate-spin mt-0.5 shrink-0" />
                    {t('A subconta é criada sozinha assim que o pagamento for confirmado. Pode fechar esta janela: o pedido fica em "Aguardando pagamento".', 'The sub-account is created by itself once payment is confirmed. You can close this window: the order stays under "Awaiting payment".')}
                  </p>
                </div>
              ) : (
                <div className="bg-red-900/20 border border-red-500/20 text-red-300 text-xs rounded-lg px-4 py-3">
                  {order.error || t('Este pedido foi cancelado.', 'This order was canceled.')}
                </div>
              )
            ) : (
            <form onSubmit={handleCreate} className="space-y-4">
              {payFirst && (
                <div>
                  <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Plano da subconta *', 'Sub-account plan *')}</label>
                  {!subPlans?.payments_ready ? (
                    <p className="text-xs text-amber-300">{t('O pagamento ainda não está configurado. Fale com o suporte.', 'Payments are not set up yet. Contact support.')}</p>
                  ) : (
                    <div className="space-y-2">
                      {subPlans.plans.map((p) => (
                        <button key={p.code} type="button" onClick={() => setCreatePlan(p.code)}
                          className={`w-full text-left rounded-lg border px-3 py-2.5 transition-colors ${createPlan === p.code ? 'border-indigo-500/60 bg-indigo-500/10' : 'border-white/[0.08] bg-field hover:border-white/[0.16]'}`}>
                          <div className="flex items-baseline justify-between gap-2">
                            <span className="text-sm font-semibold text-ink">{p.name}</span>
                            <span className="text-sm font-bold text-white">{fmt.money(p.price_cents / 100)}<span className="text-[10px] text-ink-4 font-normal">/{t('mês', 'mo')}</span></span>
                          </div>
                          <p className="text-[11px] text-ink-4 mt-0.5">{planSummary(p)}</p>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {createError && (
                <div className="bg-red-900/20 border border-red-500/20 text-red-400 text-xs rounded-lg px-4 py-3">
                  {createError}
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Nome da empresa / cliente *', 'Company / client name *')}</label>
                <input
                  type="text"
                  value={createName}
                  onChange={(e) => setCreateName(e.target.value)}
                  placeholder={t('Ex: Padaria do João', "E.g. John's Bakery")}
                  className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('E-mail do dono *', 'Owner email *')}</label>
                <input
                  type="email"
                  value={createEmail}
                  onChange={(e) => setCreateEmail(e.target.value)}
                  placeholder={t('dono@empresa.com', 'owner@company.com')}
                  className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5"
                />
                <p className="text-[10px] text-ink-4 mt-1">
                  {t('O dono recebe um link de verificação neste e-mail — o login dele só ativa depois de confirmar.', 'The owner receives a verification link at this email — their login activates only after confirming.')}
                </p>
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Nome de usuário *', 'Username *')}</label>
                <input
                  type="text"
                  value={createUsername}
                  onChange={(e) => setCreateUsername(e.target.value)}
                  placeholder={t('Ex: padariajoao', 'E.g. johnsbakery')}
                  className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Senha *', 'Password *')}</label>
                <div className="relative">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    value={createPassword}
                    onChange={(e) => setCreatePassword(e.target.value)}
                    placeholder={t('Mínimo 6 caracteres', 'Minimum 6 characters')}
                    className="w-full px-4 py-2.5 pr-10 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    className="absolute right-3 top-1/2 -translate-y-1/2 text-ink-5 hover:text-ink-3"
                  >
                    {showPassword ? <EyeOff size={14} /> : <Eye size={14} />}
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-4 mb-1.5">{t('Nome completo (opcional)', 'Full name (optional)')}</label>
                <input
                  type="text"
                  value={createFullName}
                  onChange={(e) => setCreateFullName(e.target.value)}
                  placeholder={t('Ex: João Silva', 'E.g. John Smith')}
                  className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5"
                />
              </div>

              {payFirst && subPlans?.needs_billing_info && (
                <div className="rounded-lg border border-white/[0.08] p-3 space-y-3">
                  <p className="text-[11px] text-ink-4">{t('Dados de quem paga (só na primeira compra):', 'Payer details (first purchase only):')}</p>
                  <input type="text" value={billingName} onChange={(e) => setBillingName(e.target.value)}
                    placeholder={t('Nome ou razão social', 'Name or company name')}
                    className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5" />
                  <input type="text" inputMode="numeric" value={billingDoc} onChange={(e) => setBillingDoc(e.target.value)}
                    placeholder="CPF / CNPJ"
                    className="w-full px-4 py-2.5 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:ring-1 focus:ring-indigo-500 focus:border-indigo-500 focus:outline-none placeholder-ink-5" />
                </div>
              )}

              <div className="flex gap-3 pt-1">
                <button
                  type="button"
                  onClick={closeCreate}
                  className="flex-1 py-2.5 border border-white/[0.08] text-ink-4 hover:text-white text-sm font-medium rounded-lg transition-colors"
                >
                  {t('Cancelar', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={creating || (payFirst && !subPlans?.payments_ready)}
                  className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg transition-colors"
                >
                  {creating ? t('Gerando...', 'Creating...') : payFirst ? t('Ir para o pagamento', 'Go to payment') : t('Criar Cliente', 'Create Client')}
                </button>
              </div>
            </form>
            )}
          </div>
        </div>
      )}

      {/* Modal: módulos do cliente (bloquear/liberar) */}
      {modulesOf && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/70 backdrop-blur-sm px-4">
          <div className="bg-card border border-white/[0.08] rounded-2xl p-7 w-full max-w-md">
            <div className="flex items-center justify-between mb-1">
              <h3 className="text-base font-semibold text-white flex items-center gap-2">
                <Blocks size={16} className="text-indigo-400" /> {t('Módulos', 'Modules')} — {modulesOf.brand_name}
              </h3>
              <button onClick={() => setModulesOf(null)} className="text-ink-5 hover:text-ink-3 transition-colors">
                <X size={18} />
              </button>
            </div>
            <p className="text-xs text-ink-4 mb-5">
              {t('Desligue um módulo para escondê-lo e bloqueá-lo por completo para este cliente.', 'Turn a module off to hide and fully block it for this client.')}
            </p>

            <div className="space-y-3">
              {MODULES.map((m) => {
                const blocked = blockedDraft.includes(m.key)
                return (
                  <div key={m.key} className="flex items-center justify-between gap-3 bg-field border border-white/[0.05] rounded-lg p-3">
                    <div className="min-w-0">
                      <p className={`text-sm font-medium ${blocked ? 'text-ink-4 line-through' : 'text-ink'}`}>{t(...m.label)}</p>
                      <p className="text-[11px] text-ink-4">{t(...m.desc)}</p>
                    </div>
                    <button
                      onClick={() =>
                        setBlockedDraft((prev) =>
                          blocked ? prev.filter((k) => k !== m.key) : [...prev, m.key]
                        )
                      }
                      title={blocked ? t('Bloqueado — clique para liberar', 'Blocked — click to allow') : t('Liberado — clique para bloquear', 'Allowed — click to block')}
                      className={`w-11 h-6 rounded-full relative transition-colors shrink-0 ${blocked ? 'bg-white/[0.08]' : 'bg-green-500'}`}
                    >
                      <span className={`absolute top-0.5 w-5 h-5 rounded-full bg-white transition-all ${blocked ? 'left-0.5' : 'left-[22px]'}`} />
                    </button>
                  </div>
                )
              })}
            </div>

            <div className="flex gap-3 pt-5">
              <button
                onClick={() => setModulesOf(null)}
                className="flex-1 py-2.5 border border-white/[0.08] text-ink-4 hover:text-white text-sm font-medium rounded-lg transition-colors"
              >
                {t('Cancelar', 'Cancel')}
              </button>
              <button
                onClick={saveModules}
                disabled={savingModules}
                className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg transition-colors"
              >
                {savingModules ? t('Salvando…', 'Saving…') : t('Salvar módulos', 'Save modules')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
