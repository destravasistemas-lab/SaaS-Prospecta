import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Check, Copy, Loader2, X, Sparkles, Bot, Repeat, CreditCard, QrCode, AlertTriangle } from 'lucide-react'
import api, { apiError } from '../services/api'
import { useI18n, LanguageToggle } from '../i18n'
import HelpLink from '../components/HelpLink'
import LegalEntity from '../components/LegalEntity'
import AIPackDialog from '../components/AIPackDialog'
import { makeFormat } from '../utils/format'
import { reserveTab, usePaymentPoll } from '../utils/payment'

export interface Plan {
  code: string
  name: string
  description: string | null
  price_cents: number
  limits: { users?: number | null; clients?: number | null; ai_tokens?: number | null; scheduled_posts?: number | null; storage_mb?: number | null; automations?: number | null }
  modules: string[]
  extras: string[]
  highlight: boolean
  ai_conversations: number | null
  tokens_per_conversation: number
  audience?: 'company' | 'sub_account' | 'internal'
}

interface Pending {
  payment_id: string
  value: number
  due_date: string
  invoice_url: string | null
  pix_payload: string | null
  pix_image: string | null
  auto_debit: boolean
  method?: 'card' | 'pix'
  card_refused?: boolean
  overdue?: boolean
}

type PixAutomatic = 'CREATED' | 'ACTIVE' | 'CANCELLED' | 'EXPIRED' | 'REFUSED' | 'DISABLED'

interface Status {
  status: 'unmanaged' | 'courtesy' | 'trial' | 'active' | 'past_due' | 'canceled' | 'blocked'
  allowed: boolean
  enforced: boolean
  until: string | null
  days_left: number | null
  plan: string | null
  plan_name: string | null
  subscribed: boolean
  pending: Pending | null
  is_child: boolean
  trial_days: number
  pix_automatic: PixAutomatic | null
  payment_method: 'CREDIT_CARD' | 'PIX' | null
  card_label: string | null
  checkout_url?: string | null
}

type T = (pt: string, en: string) => string

/** O que o plano inclui, montado a partir dos limites e módulos (traduzível). */
export function planFeatures(t: T, fmt: ReturnType<typeof makeFormat>, p: Plan): string[] {
  const out: string[] = []
  const users = p.limits.users
  out.push(users == null ? t('Usuários ilimitados', 'Unlimited users')
    : users === 1 ? t('1 usuário', '1 user') : t(`Até ${users} usuários`, `Up to ${users} users`))
  const clients = p.limits.clients
  if (p.audience === 'sub_account') { /* subconta não tem subcontas */ }
  else if (clients == null) out.push(t('Empresas clientes ilimitadas', 'Unlimited client companies'))
  else if (clients > 0) out.push(t(`Até ${clients} subcontas (cada uma com plano próprio)`, `Up to ${clients} sub-accounts (each with its own plan)`))
  if (p.modules.includes('whatsapp')) out.push(t('WhatsApp: atendimento, disparos, follow-ups e ligações', 'WhatsApp: inbox, broadcasts, follow-ups and calls'))
  if (p.modules.includes('instagram')) {
    out.push(t('Instagram: Direct, comentários e posts', 'Instagram: Direct, comments and posts'))
    const posts = p.limits.scheduled_posts
    const autos = p.limits.automations
    if (posts != null) out.push(t(`Até ${posts} posts agendados por vez`, `Up to ${posts} scheduled posts at a time`))
    if (autos != null) out.push(t(`Até ${autos} automações de Instagram ativas`, `Up to ${autos} active Instagram automations`))
  }
  if (p.modules.includes('ads')) out.push(t('Anúncios: diagnóstico e retorno por venda', 'Ads: diagnosis and return per sale'))
  if (p.modules.includes('ia')) {
    out.push(p.ai_conversations == null
      ? t('IA que responde no WhatsApp, sem limite de atendimentos', 'AI that replies on WhatsApp, unlimited conversations')
      : t(`IA que responde no WhatsApp: até ${fmt.int(p.ai_conversations)} atendimentos por mês`, `AI that replies on WhatsApp: up to ${fmt.int(p.ai_conversations)} conversations a month`))
  }
  return [...out, ...p.extras]
}

export default function Pricing({ embedded = false }: { embedded?: boolean }) {
  const { t, locale } = useI18n()
  const navigate = useNavigate()
  const fmt = makeFormat(locale, 'BRL')
  const logged = !!localStorage.getItem('access_token')
  const [plans, setPlans] = useState<Plan[] | null>(null)
  const [status, setStatus] = useState<Status | null>(null)
  const [buying, setBuying] = useState<Plan | null>(null)
  const [error, setError] = useState('')
  const [canceling, setCanceling] = useState(false)
  const [pack, setPack] = useState<{ conversations: number; price_cents: number } | null>(null)
  const [showPack, setShowPack] = useState(false)

  useEffect(() => {
    if (!embedded || !logged) return
    api.get('/billing/ai-pack').then(({ data }) => {
      if (!data?.is_child) setPack({ conversations: data.conversations, price_cents: data.price_cents })
    }).catch(() => {})
  }, [embedded, logged])

  const loadStatus = useCallback(async () => {
    if (!logged || !embedded) return
    try { setStatus((await api.get<Status>('/billing/status')).data) } catch { /* sem status */ }
  }, [logged, embedded])

  useEffect(() => {
    api.get<Plan[]>('/billing/plans').then(({ data }) => setPlans(data)).catch(() => setPlans([]))
    loadStatus()
  }, [loadStatus])

  // Cobrança para pagar aqui: confere a cada 15 s e ao voltar para a aba (débito automático não).
  usePaymentPoll(loadStatus, !!status?.pending && !status.pending.auto_debit)

  const [switching, setSwitching] = useState(false)
  // Cartão sem a página de pagamento na resposta: o Asaas ainda está gerando a primeira cobrança
  function warnNoCheckout(s: Status) {
    if (s.payment_method === 'CREDIT_CARD' && !s.checkout_url && !s.pending) {
      setError(t('A assinatura foi criada, mas a página de pagamento do cartão ainda não ficou pronta. Atualize esta tela em alguns segundos para cadastrar o cartão.', "The subscription was created, but the card payment page isn't ready yet. Refresh this screen in a few seconds to add the card."))
    }
  }
  async function switchMethod() {
    const toCard = status?.payment_method !== 'CREDIT_CARD'
    const tab = toCard ? reserveTab(t('Abrindo o pagamento…', 'Opening payment…')) : null
    setSwitching(true)
    setError('')
    try {
      const { data } = await api.post<Status>('/billing/payment-method', { method: toCard ? 'card' : 'pix' })
      setStatus(data)
      tab?.go(data.checkout_url)
      warnNoCheckout(data)
    } catch (e) {
      tab?.go(null)
      setError(apiError(e, t('Não foi possível trocar a forma de pagamento.', 'Could not change the payment method.')))
    } finally { setSwitching(false) }
  }

  async function cancel() {
    if (!confirm(t('Cancelar a renovação? O acesso continua até o fim do período pago.', 'Cancel renewal? Access continues until the end of the paid period.'))) return
    setCanceling(true)
    setError('')
    try { setStatus((await api.post<Status>('/billing/cancel')).data) } catch (e) {
      setError(apiError(e, t('Não foi possível cancelar.', 'Could not cancel.')))
    } finally { setCanceling(false) }
  }

  // Vencimento do Asaas vem só com a data (AAAA-MM-DD): lido como UTC, mostraria o dia anterior no Brasil.
  const date = (iso: string | null) =>
    iso ? new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T12:00:00` : iso).toLocaleDateString(locale) : ''
  const isCurrent = (p: Plan) => !!status && status.plan === p.code && ['active', 'past_due', 'trial', 'courtesy'].includes(status.status)
  const canBuy = embedded && status && !status.is_child

  return (
    <div className={embedded ? '' : 'min-h-screen bg-canvas py-12 px-4'}>
      <div className="max-w-6xl mx-auto">
        {!embedded && (
          <div className="flex justify-between items-center mb-8">
            <Link to="/" className="text-sm text-ink-4 hover:text-white">← {t('Página inicial', 'Home page')}</Link>
            <LanguageToggle compact />
          </div>
        )}
        <div className={embedded ? 'mb-6' : 'text-center mb-10'}>
          <h1 className={embedded ? 'text-2xl font-semibold text-white' : 'text-4xl font-bold text-white'}>{t('Planos e Preços', 'Plans & Pricing')}</h1>
          <p className="text-ink-4 mt-2">
            {t(`Teste grátis por ${status?.trial_days ?? 7} dias, sem cartão. Depois, mensalidade no cartão (cobrada sozinha todo mês) ou por Pix.`, `${status?.trial_days ?? 7}-day free trial, no card. Then a monthly fee by card (charged automatically every month) or Pix.`)}
          </p>
          {embedded && <HelpLink section="planos" className="mt-2" />}
        </div>

        {embedded && status && status.status !== 'unmanaged' && (
          <StatusCard status={status} date={date} canceling={canceling} onCancel={cancel} fmt={fmt}
            switching={switching} onSwitch={switchMethod} />
        )}
        {error && <p className="text-sm text-red-400 mb-4">{error}</p>}

        {plans === null ? (
          <p className="text-ink-4 text-sm">{t('Carregando planos...', 'Loading plans...')}</p>
        ) : (
          <div className="grid md:grid-cols-3 gap-5">
            {plans.filter((p) => embedded || p.audience !== 'internal').map((p) => (
              <div key={p.code} className={`relative rounded-2xl border p-6 flex flex-col ${p.highlight ? 'border-violet-500/60 bg-violet-950/20' : 'border-white/[0.08] bg-card'}`}>
                {p.audience === 'internal' && (
                  <span className="absolute -top-3 right-6 bg-amber-500 text-black text-[11px] font-semibold px-2.5 py-1 rounded-full">
                    {t('Teste interno: só você vê', 'Internal test: only you see it')}
                  </span>
                )}
                {p.highlight && (
                  <span className="absolute -top-3 left-6 flex items-center gap-1 bg-violet-600 text-white text-[11px] font-semibold px-2.5 py-1 rounded-full">
                    <Sparkles size={11} />{t('Mais escolhido', 'Most popular')}
                  </span>
                )}
                <h3 className="text-xl font-bold text-white">{p.name}</h3>
                {p.description && <p className="text-sm text-ink-4 mt-1 min-h-[40px]">{p.description}</p>}
                <p className="mt-4">
                  <span className="text-3xl font-bold text-white">{fmt.money(p.price_cents / 100)}</span>
                  <span className="text-ink-4 text-sm">{t('/mês', '/month')}</span>
                </p>
                <ul className="mt-5 space-y-2 flex-1">
                  {planFeatures(t, fmt, p).map((f) => (
                    <li key={f} className="flex gap-2 text-sm text-ink-2"><Check size={15} className="text-emerald-400 shrink-0 mt-0.5" />{f}</li>
                  ))}
                </ul>
                <div className="mt-6">
                  {!embedded ? (
                    <button onClick={() => navigate(logged ? '/app/planos' : '/login?mode=signup')}
                      className={`w-full py-2.5 rounded-lg text-sm font-semibold ${p.highlight ? 'bg-violet-600 hover:bg-violet-500 text-white' : 'border border-white/[0.12] text-ink-2 hover:text-white'}`}>
                      {t('Começar teste grátis', 'Start free trial')}
                    </button>
                  ) : status?.subscribed && status.plan === p.code && status.pending && !status.pending.auto_debit ? (
                    <p className="text-center text-sm text-amber-300 font-medium py-2.5">{t('Aguardando pagamento', 'Awaiting payment')}</p>
                  ) : isCurrent(p) && status?.subscribed ? (
                    <p className="text-center text-sm text-emerald-300 font-medium py-2.5">{t('Seu plano atual', 'Your current plan')}</p>
                  ) : canBuy ? (
                    <button onClick={() => { setError(''); setBuying(p) }}
                      className={`w-full py-2.5 rounded-lg text-sm font-semibold ${p.highlight ? 'bg-violet-600 hover:bg-violet-500 text-white' : 'border border-white/[0.12] text-ink-2 hover:text-white'}`}>
                      {status?.subscribed ? t('Mudar para este plano', 'Switch to this plan') : t('Assinar', 'Subscribe')}
                    </button>
                  ) : status?.is_child ? (
                    <p className="text-center text-xs text-ink-4 py-2.5">{t('A assinatura desta empresa é feita pela agência.', "This company's subscription is handled by the agency.")}</p>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}

        {pack && (
          <div className="mt-10">
            <h2 className="text-lg font-bold text-white mb-3">{t('Avulsos', 'Add-ons')}</h2>
            <div className="bg-card border border-white/[0.08] rounded-2xl p-5 flex flex-wrap sm:flex-nowrap items-center gap-4 max-w-3xl">
              <span className="w-11 h-11 shrink-0 rounded-xl bg-violet-600/20 flex items-center justify-center">
                <Bot size={20} className="text-violet-300" />
              </span>
              <div className="flex-1 min-w-0">
                <p className="text-white font-semibold">{t(`Pacote de IA: +${pack.conversations} atendimentos`, `AI pack: +${pack.conversations} conversations`)}</p>
                <p className="text-ink-4 text-sm">{t('Usado depois da franquia do plano. Pago por Pix e não vence.', 'Used after the plan allowance. Paid by Pix and never expires.')}</p>
              </div>
              <div className="flex items-center gap-3 max-sm:w-full max-sm:justify-between">
                <span className="text-white font-bold">{fmt.money(pack.price_cents / 100)}</span>
                <button onClick={() => setShowPack(true)} className="px-4 py-2 rounded-lg bg-violet-600 hover:bg-violet-500 text-white text-sm font-semibold">
                  {t('Comprar', 'Buy')}
                </button>
              </div>
            </div>
          </div>
        )}

        <div className="mt-12 max-w-3xl mx-auto space-y-5">
          <h2 className="text-lg font-bold text-white">{t('Perguntas Frequentes', 'FAQ')}</h2>
          {[
            [t('Como funciona o teste grátis?', 'How does the free trial work?'),
              t('Depois que seu cadastro é aprovado, você usa tudo por alguns dias sem pagar nada e sem cartão. Antes de terminar, o painel avisa para você escolher um plano.', 'Once your sign-up is approved, you use everything for a few days without paying and without a card. Before it ends, the panel reminds you to pick a plan.')],
            [t('Como eu pago?', 'How do I pay?'),
              t('A cobrança é mensal pelo Asaas. No cartão, você digita o cartão uma vez na página segura do Asaas e as mensalidades são cobradas nele sozinhas. No Pix, o QR Code aparece aqui todo mês (ou sai sozinho no vencimento, se você ativar o Pix Automático no banco). Dá para trocar a forma de pagamento quando quiser.', 'Billing is monthly through Asaas. By card, you enter the card once on Asaas’ secure page and monthly fees are charged to it automatically. By Pix, the QR code shows up here every month (or is debited on the due date if you turn on Automatic Pix in your bank). You can switch the payment method anytime.')],
            [t('Posso trocar de plano ou cancelar?', 'Can I switch plans or cancel?'),
              t('Sim, quando quiser. Ao cancelar, o acesso continua até o fim do período já pago.', 'Yes, anytime. If you cancel, access continues until the end of the period you already paid.')],
            [t('O plano inclui as mensagens do WhatsApp e os anúncios?', 'Does the plan include WhatsApp messages and ads?'),
              t('Não. A Meta cobra direto na sua conta as mensagens do WhatsApp (por mensagem entregue; o painel mostra o custo estimado do mês) e o que você investe em anúncios.', 'No. Meta charges your account directly for WhatsApp messages (per delivered message; the panel shows the estimated monthly cost) and what you spend on ads.')],
          ].map(([q, a]) => (
            <div key={q}>
              <h3 className="text-ink font-semibold mb-1">{q}</h3>
              <p className="text-ink-4 text-sm">{a}</p>
            </div>
          ))}
        </div>
        {!embedded && <LegalEntity className="mt-12 text-center text-xs text-ink-4" />}
      </div>

      {showPack && <AIPackDialog onClose={() => setShowPack(false)} onPaid={() => setShowPack(false)} />}
      {buying && (
        <SubscribeDialog plan={buying} fmt={fmt} onClose={() => setBuying(null)}
          onDone={(s) => { setBuying(null); setStatus(s); warnNoCheckout(s) }} />
      )}
    </div>
  )
}

function StatusCard({ status, date, canceling, onCancel, fmt, switching, onSwitch }: {
  status: Status
  date: (iso: string | null) => string
  canceling: boolean
  onCancel: () => void
  fmt: ReturnType<typeof makeFormat>
  switching: boolean
  onSwitch: () => void
}) {
  const { t } = useI18n()
  const [copied, setCopied] = useState(false)
  const [confirmSwitch, setConfirmSwitch] = useState(false)
  const s = status
  const onCard = s.payment_method === 'CREDIT_CARD'
  const cardProblem = !!s.pending && s.pending.method === 'card' && (!!s.pending.card_refused || !!s.pending.overdue)
  const text = {
    courtesy: s.until ? t(`Acesso liberado como cortesia até ${date(s.until)}.`, `Access granted as a courtesy until ${date(s.until)}.`) : t('Acesso liberado como cortesia, sem prazo.', 'Access granted as a courtesy, with no end date.'),
    trial: s.days_left === 0 ? t('Seu teste grátis termina hoje.', 'Your free trial ends today.') : t(`Teste grátis: faltam ${s.days_left} dia(s), até ${date(s.until)}.`, `Free trial: ${s.days_left} day(s) left, until ${date(s.until)}.`),
    active: t(`Plano ${s.plan_name ?? ''} ativo até ${date(s.until)}.`, `${s.plan_name ?? ''} plan active until ${date(s.until)}.`),
    past_due: t(`Pagamento em atraso. Pague até ${date(s.until)} para não pausar o acesso.`, `Payment overdue. Pay by ${date(s.until)} to keep access.`),
    canceled: s.until ? t(`Assinatura cancelada. Acesso até ${date(s.until)}.`, `Subscription canceled. Access until ${date(s.until)}.`) : t('Assinatura cancelada.', 'Subscription canceled.'),
    blocked: t('Seu acesso está pausado. Escolha um plano para continuar.', 'Your access is paused. Choose a plan to continue.'),
    unmanaged: '',
  }[s.status]
  const tone = s.status === 'blocked' || s.status === 'past_due' ? 'border-red-500/30 bg-red-950/20 text-red-200'
    : s.status === 'trial' ? 'border-amber-500/30 bg-amber-950/15 text-amber-200'
    : 'border-emerald-500/25 bg-emerald-950/15 text-emerald-200'

  return (
    <div className={`border rounded-2xl p-5 mb-6 ${tone}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-medium">{text}</p>
        {s.subscribed && !s.is_child && (
          <button onClick={onCancel} disabled={canceling} className="text-xs text-ink-4 hover:text-red-300 underline disabled:opacity-50">
            {t('Cancelar renovação', 'Cancel renewal')}
          </button>
        )}
      </div>
      {s.subscribed && !s.is_child && (
        <div className="mt-3 text-xs text-ink-3">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {onCard ? <CreditCard size={13} className="shrink-0" /> : <QrCode size={13} className="shrink-0" />}
            <span>
              {t('Forma de pagamento:', 'Payment method:')}{' '}
              <b className="text-ink-2 font-medium">
                {onCard
                  ? (s.card_label ? t(`Cartão ${s.card_label}`, `Card ${s.card_label}`) : t('Cartão (falta cadastrar)', 'Card (not added yet)'))
                  : s.pix_automatic === 'ACTIVE' ? t('Pix Automático', 'Automatic Pix') : 'Pix'}
              </b>
            </span>
            {!confirmSwitch && (
              <button onClick={() => setConfirmSwitch(true)} className="underline hover:text-white">
                {onCard ? t('Trocar para Pix', 'Switch to Pix') : t('Trocar para cartão', 'Switch to card')}
              </button>
            )}
          </div>
          {confirmSwitch && (
            <div className="mt-2 bg-black/20 rounded-lg p-3 space-y-2 max-w-lg">
              <p className="text-ink-2">
                {onCard
                  ? t('A assinatura é refeita no mesmo plano e valor. As próximas mensalidades aparecem aqui com o QR Code do Pix.', 'The subscription is recreated with the same plan and price. Upcoming monthly fees show up here with the Pix QR code.')
                  : t('A assinatura é refeita no mesmo plano e valor. A página segura do Asaas abre em outra aba para você digitar o cartão; as próximas mensalidades são cobradas nele sozinhas.', "The subscription is recreated with the same plan and price. Asaas' secure page opens in a new tab for you to enter the card; upcoming monthly fees are charged to it automatically.")}
              </p>
              <div className="flex gap-2">
                <button onClick={() => { setConfirmSwitch(false); onSwitch() }} disabled={switching}
                  className="px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 disabled:opacity-50 text-white font-semibold">
                  {switching ? t('Trocando…', 'Switching…') : onCard ? t('Trocar para Pix', 'Switch to Pix') : t('Trocar para cartão', 'Switch to card')}
                </button>
                <button onClick={() => setConfirmSwitch(false)} className="px-3 py-1.5 rounded-lg border border-white/[0.12] hover:text-white">
                  {t('Voltar', 'Back')}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      {s.pix_automatic === 'ACTIVE' && !onCard && (
        <p className="mt-3 flex items-center gap-1.5 text-xs text-emerald-300">
          <Repeat size={13} className="shrink-0" />
          {t('Pix Automático ativo: as mensalidades são debitadas no vencimento, sem precisar pagar aqui.', 'Automatic Pix is on: monthly fees are debited on the due date, no need to pay here.')}
        </p>
      )}
      {s.subscribed && !onCard && (s.pix_automatic === 'CANCELLED' || s.pix_automatic === 'EXPIRED' || s.pix_automatic === 'REFUSED') && (
        <p className="mt-3 flex items-center gap-1.5 text-xs text-ink-3">
          <Repeat size={13} className="shrink-0" />
          {t('Pix Automático desligado. As próximas mensalidades aparecem aqui para pagar por Pix, boleto ou cartão.', 'Automatic Pix is off. Upcoming monthly fees show up here to pay by Pix, bank slip or card.')}
        </p>
      )}
      {s.pending?.auto_debit && (
        <div className="mt-4 flex items-center gap-2.5 bg-black/20 rounded-xl p-4 text-sm text-ink-2">
          {s.pending.method === 'card' ? <CreditCard size={16} className="text-emerald-400 shrink-0" /> : <Repeat size={16} className="text-emerald-400 shrink-0" />}
          {s.pending.method === 'card'
            ? t(`A mensalidade de ${fmt.money(s.pending.value)} será cobrada no cartão ${s.card_label ?? ''} em ${date(s.pending.due_date)}. Não precisa pagar aqui.`,
                `The ${fmt.money(s.pending.value)} monthly fee will be charged to card ${s.card_label ?? ''} on ${date(s.pending.due_date)}. No need to pay here.`)
            : t(`A mensalidade de ${fmt.money(s.pending.value)} será debitada pelo Pix Automático em ${date(s.pending.due_date)}. Não precisa pagar aqui.`,
                `The ${fmt.money(s.pending.value)} monthly fee will be debited by Automatic Pix on ${date(s.pending.due_date)}. No need to pay here.`)}
        </div>
      )}
      {s.pending && !s.pending.auto_debit && s.pending.method === 'card' && (
        <div className={`mt-4 rounded-xl p-4 text-sm space-y-2 ${cardProblem ? 'bg-red-950/30 border border-red-500/30' : 'bg-black/20'}`}>
          <p className="font-semibold text-white flex items-center gap-1.5">
            {cardProblem ? <AlertTriangle size={15} className="text-red-300 shrink-0" /> : <CreditCard size={15} className="shrink-0" />}
            {t(`Cobrança de ${fmt.money(s.pending.value)} · vence ${date(s.pending.due_date)}`, `Charge of ${fmt.money(s.pending.value)} · due ${date(s.pending.due_date)}`)}
          </p>
          <p className="text-ink-2">
            {cardProblem
              ? t('Não conseguimos cobrar no cartão (recusado ou vencido). Abra a fatura e pague com outro cartão para não pausar o acesso.', "We couldn't charge the card (declined or overdue). Open the invoice and pay with another card to keep access.")
              : t('Falta cadastrar o cartão: abra a página segura do Asaas e digite o cartão uma vez. As próximas mensalidades são cobradas nele sozinhas.', "The card isn't added yet: open Asaas' secure page and enter the card once. Upcoming monthly fees are charged to it automatically.")}
          </p>
          {s.pending.invoice_url && (
            <a href={s.pending.invoice_url} target="_blank" rel="noreferrer"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 text-white text-xs font-semibold no-underline">
              <CreditCard size={13} />{cardProblem ? t('Atualizar cartão e pagar', 'Update card and pay') : t('Pagar com cartão', 'Pay by card')}
            </a>
          )}
          <p className="flex items-center gap-1.5 text-[11px] text-ink-4"><Loader2 size={11} className="animate-spin" />{t('A tela atualiza sozinha quando o pagamento for confirmado.', 'This screen updates by itself when payment is confirmed.')}</p>
        </div>
      )}
      {s.pending && !s.pending.auto_debit && s.pending.method !== 'card' && (
        <div className="mt-4 flex flex-col sm:flex-row gap-4 items-start bg-black/20 rounded-xl p-4">
          {s.pending.pix_image && <img src={`data:image/png;base64,${s.pending.pix_image}`} alt="QR Code Pix" className="w-36 h-36 rounded-lg bg-white p-1.5 shrink-0" />}
          <div className="text-sm text-ink-2 space-y-2">
            <p className="font-semibold text-white">{t(`Cobrança de ${fmt.money(s.pending.value)} · vence ${date(s.pending.due_date)}`, `Charge of ${fmt.money(s.pending.value)} · due ${date(s.pending.due_date)}`)}</p>
            {s.pending.pix_payload && (
              <button onClick={async () => { await navigator.clipboard.writeText(s.pending!.pix_payload!); setCopied(true); window.setTimeout(() => setCopied(false), 2000) }}
                className="flex items-center gap-1.5 px-3 py-1.5 border border-white/[0.12] rounded-lg text-xs hover:text-white">
                {copied ? <Check size={13} className="text-emerald-400" /> : <Copy size={13} />}{copied ? t('Copiado', 'Copied') : t('Copiar Pix copia e cola', 'Copy Pix code')}
              </button>
            )}
            {s.pix_automatic === 'CREATED' && s.pending.pix_payload && (
              <p className="flex items-start gap-1.5 text-xs text-emerald-200 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-2.5 py-2 max-w-sm">
                <Repeat size={13} className="mt-0.5 shrink-0" />
                {t('Pague pelo app do banco e aceite o Pix Automático quando ele aparecer no final: as próximas mensalidades saem sozinhas no vencimento. Dá para cancelar quando quiser no app do banco.',
                   'Pay in your bank app and accept Automatic Pix when it shows up at the end: upcoming monthly fees are paid on the due date by themselves. You can cancel anytime in your bank app.')}
              </p>
            )}
            {s.pending.invoice_url && (
              <a href={s.pending.invoice_url} target="_blank" rel="noreferrer" className="block text-xs text-violet-300 underline">
                {t('Pagar com cartão ou boleto', 'Pay by card or bank slip')}
              </a>
            )}
            <p className="flex items-center gap-1.5 text-[11px] text-ink-4"><Loader2 size={11} className="animate-spin" />{t('A tela atualiza sozinha quando o pagamento for confirmado.', 'This screen updates by itself when payment is confirmed.')}</p>
          </div>
        </div>
      )}
    </div>
  )
}

function SubscribeDialog({ plan, fmt, onClose, onDone }: {
  plan: Plan
  fmt: ReturnType<typeof makeFormat>
  onClose: () => void
  onDone: (s: Status) => void
}) {
  const { t } = useI18n()
  const [name, setName] = useState('')
  const [doc, setDoc] = useState('')
  const [method, setMethod] = useState<'card' | 'pix'>('card')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const input = 'w-full px-3 py-2 bg-field border border-white/[0.08] text-ink text-sm rounded-lg focus:border-indigo-500 focus:outline-none'

  async function submit() {
    // Cartão: a página do Asaas abre em outra aba (a aba é aberta já no clique para não ser bloqueada)
    const tab = method === 'card' ? reserveTab(t('Abrindo o pagamento…', 'Opening payment…')) : null
    setSaving(true)
    setError('')
    try {
      const { data } = await api.post<Status>('/billing/subscribe', { plan: plan.code, name: name.trim(), document: doc, method })
      tab?.go(data.checkout_url)
      onDone(data)
    } catch (e) {
      tab?.go(null)
      setError(apiError(e, t('Não foi possível assinar agora.', 'Could not subscribe right now.')))
    } finally { setSaving(false) }
  }

  const options: { key: 'card' | 'pix'; icon: typeof CreditCard; title: string; text: string; best?: boolean }[] = [
    { key: 'card', icon: CreditCard, best: true, title: t('Cartão — cobrado automaticamente todo mês', 'Card — charged automatically every month'),
      text: t('Você digita o cartão uma vez na página segura do Asaas, que abre em outra aba.', "You enter the card once on Asaas' secure page, which opens in a new tab.") },
    { key: 'pix', icon: QrCode, title: 'Pix',
      text: t('O QR Code aparece aqui todo mês. Se o seu banco oferecer, dá para ativar o Pix Automático.', 'The QR code shows up here every month. If your bank offers it, you can turn on Automatic Pix.') },
  ]

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4">
      <div className="bg-card border border-white/[0.08] rounded-2xl p-6 w-full max-w-sm max-h-[92vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-1">
          <h3 className="text-base font-semibold text-white">{t(`Assinar o plano ${plan.name}`, `Subscribe to ${plan.name}`)}</h3>
          <button onClick={onClose} aria-label={t('Fechar', 'Close')} className="text-ink-5 hover:text-ink-3"><X size={18} /></button>
        </div>
        <p className="text-sm text-ink-4 mb-4">{t(`${fmt.money(plan.price_cents / 100)} por mês. Os dados abaixo vão na cobrança.`, `${fmt.money(plan.price_cents / 100)} a month. The details below go on the invoice.`)}</p>
        <label className="block text-[11px] text-ink-4 mb-1">{t('Nome ou razão social', 'Name or company name')}</label>
        <input value={name} onChange={(e) => setName(e.target.value)} className={`${input} mb-3`} />
        <label className="block text-[11px] text-ink-4 mb-1">CPF ou CNPJ</label>
        <input value={doc} onChange={(e) => setDoc(e.target.value)} inputMode="numeric" className={`${input} mb-4`} />
        <p className="text-[11px] text-ink-4 mb-1.5">{t('Forma de pagamento', 'Payment method')}</p>
        <div className="space-y-2 mb-4" role="radiogroup">
          {options.map(({ key, icon: Icon, title, text, best }) => (
            <button key={key} type="button" role="radio" aria-checked={method === key} onClick={() => setMethod(key)}
              className={`w-full text-left rounded-xl border p-3 flex gap-2.5 ${method === key ? 'border-violet-500/60 bg-violet-600/10' : 'border-white/[0.08] hover:border-white/[0.16]'}`}>
              <Icon size={17} className={`shrink-0 mt-0.5 ${method === key ? 'text-violet-300' : 'text-ink-4'}`} />
              <span className="min-w-0">
                <span className="flex flex-wrap items-center gap-1.5 text-sm text-white font-medium">
                  {title}
                  {best && <span className="text-[10px] font-semibold text-emerald-300 bg-emerald-500/10 px-1.5 py-0.5 rounded-full">{t('Recomendado', 'Recommended')}</span>}
                </span>
                <span className="block text-[11px] text-ink-4 mt-0.5">{text}</span>
              </span>
            </button>
          ))}
        </div>
        {error && <p className="text-xs text-red-400 mb-3">{error}</p>}
        <button onClick={submit} disabled={saving || name.trim().length < 2 || doc.replace(/\D/g, '').length < 11}
          className="w-full py-2.5 bg-violet-600 hover:bg-violet-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg">
          {saving ? t('Gerando a cobrança…', 'Creating the charge…') : method === 'card' ? t('Ir para o pagamento com cartão', 'Go to card payment') : t('Gerar Pix', 'Create Pix')}
        </button>
      </div>
    </div>
  )
}
