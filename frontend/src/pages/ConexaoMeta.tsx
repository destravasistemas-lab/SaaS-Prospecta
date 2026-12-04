import { useEffect, useRef, useState } from 'react'
import api, { apiError } from '../services/api'
import { useI18n } from '../i18n'
import HelpLink from '../components/HelpLink'
import CallingSettingsPanel from '../components/CallingSettingsPanel'

type Provider = 'instagram' | 'whatsapp' | 'ads'

declare global {
  interface Window {
    FB?: any
    fbAsyncInit?: () => void
  }
}

function loadFacebookSdk(appId: string, graphVersion = 'v21.0'): Promise<void> {
  return new Promise((resolve) => {
    if (window.FB) {
      resolve()
      return
    }
    window.fbAsyncInit = () => {
      window.FB!.init({ appId, autoLogAppEvents: true, xfbml: false, version: graphVersion })
      resolve()
    }
    if (document.getElementById('facebook-jssdk')) return
    const script = document.createElement('script')
    script.id = 'facebook-jssdk'
    script.src = 'https://connect.facebook.net/en_US/sdk.js'
    script.async = true
    script.defer = true
    document.body.appendChild(script)
  })
}

interface Connection {
  id: string
  provider: Provider
  page_id: string | null
  ig_business_account_id: string | null
  waba_id: string | null
  phone_number: string | null
  ad_account_id: string | null
  status: 'active' | 'expired' | 'needs_reauth' | 'revoked'
  expires_at: string | null
  scopes: string[]
  created_at: string
  /** WhatsApp: o número continua no app WhatsApp Business do celular */
  coexistence?: boolean
  sync?: WaSync | null
}

/** Importação de contatos e conversas do app do celular (coexistência) */
interface WaSync {
  history: 'pending' | 'running' | 'done' | 'declined' | 'error'
  history_progress: number | null
  history_error: string | null
  contacts: 'pending' | 'requested' | 'error'
  contacts_count: number
  contacts_error: string | null
  can_retry: boolean
  disconnected: { event: string; reason: string | null } | null
}

type WaMode = 'app' | 'new'

type T = (pt: string, en: string) => string

/** O que muda ao conectar este número (resposta de /whatsapp/number-check). */
interface NumberConflicts {
  own: { phone_number: string | null; status: string; same_number: boolean } | null
  elsewhere: { company: string | null; same_agency: boolean }[]
  needs_confirmation: boolean
}

/** Detalhe específico do provider mostrado no card quando conectado. */
function connectionDetail(conn: Connection, t: T): string | null {
  switch (conn.provider) {
    case 'whatsapp':
      return conn.phone_number
        ? `${t('Número', 'Number')}: ${conn.phone_number}${conn.waba_id ? ` · WABA ${conn.waba_id}` : ''}`
        : conn.waba_id ? `WABA: ${conn.waba_id}` : null
    case 'instagram':
      return conn.ig_business_account_id
        ? `${t('Conta IG', 'IG account')}: ${conn.ig_business_account_id}${conn.page_id ? ` · ${t('Página', 'Page')} ${conn.page_id}` : ''}`
        : conn.page_id ? `${t('Página', 'Page')}: ${conn.page_id}` : null
    case 'ads':
      return conn.ad_account_id ? `${t('Conta de anúncios', 'Ad account')}: ${conn.ad_account_id}` : null
  }
}

interface ProviderInfo {
  key: Provider
  label: string
  icon: string
  description: string
}

function providers(t: T): ProviderInfo[] {
  return [
    {
      key: 'instagram',
      label: 'Instagram',
      icon: '📸',
      description: t(
        'Direct, comentários, publicação de posts e métricas da sua conta profissional.',
        'Direct messages, comments, post publishing and insights for your professional account.',
      ),
    },
    {
      key: 'whatsapp',
      label: 'WhatsApp Business',
      icon: '💬',
      description: t(
        'Conecte o número que você já usa no WhatsApp Business do celular (ele continua no app) ou um número novo só para o Prospecta.',
        'Connect the number you already use on the WhatsApp Business app (it stays on the phone) or a new number just for Prospecta.',
      ),
    },
    {
      key: 'ads',
      label: 'Meta Ads',
      icon: '📊',
      description: t(
        'Crie e acompanhe campanhas, conjuntos e anúncios, e receba leads dos formulários.',
        'Create and track campaigns, ad sets and ads, and receive leads from forms.',
      ),
    },
  ]
}

function statusLabel(status: Connection['status'], t: T): string {
  return {
    active: t('Conectado', 'Connected'),
    expired: t('Expirado', 'Expired'),
    needs_reauth: t('Reautenticação necessária', 'Re-authentication required'),
    revoked: t('Revogado', 'Revoked'),
  }[status]
}

const STATUS_COLOR: Record<Connection['status'], string> = {
  active: 'text-green-400',
  expired: 'text-yellow-400',
  needs_reauth: 'text-orange-400',
  revoked: 'text-red-400',
}

type ModalState = 'waiting' | 'success' | null

/** Regra da Meta: o número conecta sem verificar o portfólio, mas com limite baixo. */
function BusinessVerificationNotice() {
  const { t } = useI18n()
  return (
    <div className="mt-4 rounded-lg border border-amber-400/20 bg-amber-500/[0.06] px-4 py-3 text-xs text-amber-100/80 space-y-1.5">
      <p className="font-semibold text-amber-200">
        {t('Verifique a empresa no Meta Business (portfólio empresarial)', 'Verify your business in Meta Business (business portfolio)')}
      </p>
      <p>
        {t(
          'O número conecta sem a verificação, mas a Meta limita: mensagens que a empresa inicia (disparos, templates e follow-ups) chegam a no máximo 250 contatos diferentes a cada 24 horas, somando todos os números do portfólio, e o portfólio pode ter até 2 números.',
          'The number connects without verification, but Meta sets limits: messages your business starts (broadcasts, templates and follow-ups) reach at most 250 different contacts every 24 hours, across all numbers in the portfolio, and the portfolio can have up to 2 numbers.',
        )}
      </p>
      <p>
        {t(
          'Com a empresa verificada, a Meta confere a qualidade das mensagens e sobe o limite para 2.000 contatos por dia e até 20 números. Depois ele sobe sozinho (10 mil, 100 mil, ilimitado) quando a qualidade é boa e você usa pelo menos metade do limite em 7 dias. Responder quem te chamou não conta no limite.',
          'With a verified business, Meta checks message quality and raises the limit to 2,000 contacts a day and up to 20 numbers. After that it rises by itself (10K, 100K, unlimited) when quality is good and you use at least half the limit within 7 days. Replying to people who message you does not count toward the limit.',
        )}
      </p>
      <p>
        {t(
          'Sem verificar também dá para chegar a 2.000: entregue templates de boa qualidade para 2.000 contatos diferentes em 30 dias.',
          'You can also reach 2,000 without verifying: deliver good-quality templates to 2,000 different contacts within 30 days.',
        )}
      </p>
      <a
        href="https://www.facebook.com/business/help/2058515294227817"
        target="_blank"
        rel="noreferrer"
        className="inline-block text-amber-200 underline hover:text-white"
      >
        {t('Como verificar a empresa na Meta', 'How to verify your business with Meta')}
      </a>
    </div>
  )
}

/** Número no app do celular e no Prospecta: o que foi importado e o que não funciona nesse modo. */
function CoexistenceStatus({ conn, onRetry, retrying }: { conn: Connection; onRetry: () => void; retrying: boolean }) {
  const { t } = useI18n()
  const sync = conn.sync
  if (!sync) return null
  let history: string
  let tone = 'text-ink-3'
  if (sync.history === 'done') {
    history = t('Conversas dos últimos 6 meses copiadas para o Prospecta.', 'Conversations from the last 6 months copied to Prospecta.')
  } else if (sync.history === 'running') {
    history = sync.history_progress != null
      ? t(`Copiando suas conversas do celular… ${sync.history_progress}%`, `Copying your phone conversations… ${sync.history_progress}%`)
      : t('Copiando suas conversas do celular… Deixe o WhatsApp Business aberto no celular por alguns minutos.', 'Copying your phone conversations… Keep WhatsApp Business open on your phone for a few minutes.')
  } else if (sync.history === 'declined') {
    history = t('As conversas antigas não foram copiadas: o compartilhamento do histórico foi recusado no app. As novas aparecem normalmente.', "Old conversations weren't copied: history sharing was declined in the app. New ones show up normally.")
  } else if (sync.history === 'error') {
    history = t(`A Meta não aceitou copiar as conversas antigas: ${sync.history_error ?? ''}`, `Meta didn't accept copying old conversations: ${sync.history_error ?? ''}`)
    tone = 'text-amber-300'
  } else {
    history = t('As conversas antigas ainda não foram pedidas à Meta.', "Old conversations haven't been requested from Meta yet.")
  }
  return (
    <div className="mt-4 rounded-lg border border-emerald-400/15 bg-emerald-500/[0.05] px-4 py-3 text-xs space-y-1.5">
      <p className="font-semibold text-emerald-300">
        {t('Também no app WhatsApp Business do celular', 'Also on the WhatsApp Business phone app')}
      </p>
      <p className="text-ink-3">
        {t(
          'O que chega e o que você responde pelo celular aparece aqui também. Quando alguém responde pelo celular, a IA pausa naquela conversa.',
          'What comes in and what you reply from the phone shows up here too. When someone replies from the phone, the AI pauses in that conversation.',
        )}
      </p>
      <p className={tone}>{history}</p>
      {sync.contacts_count > 0 && (
        <p className="text-ink-3">
          {t(`${sync.contacts_count} contatos do celular usados para dar nome aos leads.`, `${sync.contacts_count} phone contacts used to name leads.`)}
        </p>
      )}
      {sync.contacts === 'error' && (
        <p className="text-amber-300">{t(`A Meta não aceitou copiar os contatos: ${sync.contacts_error ?? ''}`, `Meta didn't accept copying contacts: ${sync.contacts_error ?? ''}`)}</p>
      )}
      {sync.can_retry && (
        <button
          onClick={onRetry}
          disabled={retrying}
          className="mt-1 px-3 py-1.5 bg-white/[0.06] border border-white/[0.1] text-ink-2 rounded-lg text-xs font-medium hover:bg-white/[0.1] disabled:opacity-50"
        >
          {retrying ? t('Pedindo…', 'Requesting…') : t('Tentar copiar de novo', 'Try copying again')}
        </button>
      )}
      <p className="text-ink-5">
        {t(
          'Neste modo a Meta não faz ligações pela API (elas continuam pelo celular), e o envio fica limitado a 20 mensagens por segundo. Abra o app no celular pelo menos a cada 14 dias para a conexão não cair.',
          "In this mode Meta doesn't place calls through the API (they keep working on the phone), and sending is limited to 20 messages per second. Open the app on the phone at least every 14 days so the connection doesn't drop.",
        )}
      </p>
    </div>
  )
}

/** Antes de abrir o cadastro da Meta: número que continua no app ou número novo só na API. */
function WhatsAppModeDialog({ onPick, onClose }: { onPick: (mode: WaMode) => void; onClose: () => void }) {
  const { t } = useI18n()
  const changes = [
    t('Suas conversas e contatos continuam no celular.', 'Your chats and contacts stay on the phone.'),
    t('Grupos não aparecem no Prospecta.', "Groups don't show up in Prospecta."),
    t('No app, mensagens temporárias e de visualização única são desligadas, e as listas de transmissão ficam só para leitura.', 'In the app, disappearing and view-once messages are turned off, and broadcast lists become read-only.'),
    t('Os aparelhos conectados (WhatsApp Web, computador) são desconectados: é só conectar de novo. O WhatsApp para Windows não funciona nesse modo.', 'Linked devices (WhatsApp Web, desktop) are disconnected: just link them again. WhatsApp for Windows does not work in this mode.'),
    t('Ligações continuam só pelo celular.', 'Calls keep working only on the phone.'),
  ]
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/60 backdrop-blur-sm px-4">
      <div className="bg-card border border-white/[0.08] rounded-2xl w-full max-w-lg max-h-[92vh] overflow-y-auto p-6 space-y-4">
        <div>
          <h3 className="text-ink font-semibold text-base">{t('Como você quer conectar o WhatsApp?', 'How do you want to connect WhatsApp?')}</h3>
          <p className="text-ink-4 text-xs mt-1">{t('Nas duas opções a janela da Meta abre em seguida.', "In both options Meta's window opens next.")}</p>
        </div>

        <button
          onClick={() => onPick('app')}
          className="w-full text-left rounded-xl border border-emerald-400/30 bg-emerald-500/[0.06] hover:bg-emerald-500/[0.1] p-4 transition-colors"
        >
          <p className="text-ink font-semibold text-sm">
            {t('Já uso o WhatsApp Business no celular', 'I already use WhatsApp Business on my phone')}
            <span className="ml-2 text-[10px] font-semibold uppercase tracking-wide text-emerald-300">{t('Recomendado', 'Recommended')}</span>
          </p>
          <p className="text-ink-3 text-xs mt-1.5">
            {t(
              'O número continua funcionando no app do celular e passa a aparecer também no Prospecta. As conversas dos últimos 6 meses são copiadas para cá, se você permitir no app.',
              'The number keeps working on the phone app and also shows up in Prospecta. Conversations from the last 6 months are copied here, if you allow it in the app.',
            )}
          </p>
          <ul className="mt-2 space-y-1 text-ink-4 text-[11px] list-disc pl-4">
            {changes.map((c) => <li key={c}>{c}</li>)}
          </ul>
          <p className="text-ink-5 text-[11px] mt-2">
            {t(
              'Precisa do app WhatsApp Business (não o WhatsApp comum) atualizado. A Meta manda uma mensagem no app: toque em Conectar e confirme por lá.',
              'Requires the WhatsApp Business app (not regular WhatsApp), up to date. Meta sends a message in the app: tap Connect and confirm there.',
            )}
          </p>
        </button>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <button
            onClick={() => onPick('new')}
            title={t(
              'Para um número que não está em nenhum WhatsApp. Ele funciona só pelo Prospecta (sem o app no celular), com ligações pelo navegador.',
              "For a number that isn't on any WhatsApp. It works only through Prospecta (no phone app), with calls in the browser.",
            )}
            className="text-left text-xs text-ink-4 underline decoration-white/20 underline-offset-2 hover:text-ink-2"
          >
            {t('Prefiro um número só no Prospecta (sem o app, com ligações pelo navegador)', 'I prefer a number only in Prospecta (no app, with calls in the browser)')}
          </button>
          <button onClick={onClose} className="ml-auto text-ink-5 text-xs hover:text-ink-3">
            {t('Cancelar', 'Cancel')}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function ConexaoMeta() {
  const { t, locale } = useI18n()
  const PROVIDERS = providers(t)

  // Registro do número na Cloud API (POST /whatsapp/register)
  const [showRegister, setShowRegister] = useState(false)
  const [pin, setPin] = useState('')
  const [registering, setRegistering] = useState(false)
  const [registerMsg, setRegisterMsg] = useState<{ ok: boolean; text: string } | null>(null)

  async function handleRegister(e: React.FormEvent) {
    e.preventDefault()
    if (!/^\d{6}$/.test(pin)) {
      setRegisterMsg({ ok: false, text: t('O PIN precisa ter 6 dígitos.', 'The PIN must have 6 digits.') })
      return
    }
    setRegistering(true)
    setRegisterMsg(null)
    try {
      await api.post('/whatsapp/register', { pin })
      setRegisterMsg({ ok: true, text: t('Número registrado! Já pode enviar mensagens.', 'Number registered! You can send messages now.') })
      setPin('')
    } catch (err: any) {
      setRegisterMsg({ ok: false, text: apiError(err, t('Não foi possível registrar o número.', 'Could not register the number.')) })
    } finally {
      setRegistering(false)
    }
  }
  const accountId = localStorage.getItem('tenant_id') ?? localStorage.getItem('account_id') ?? ''
  const [connections, setConnections] = useState<Connection[]>([])
  const [loading, setLoading] = useState(true)
  const [connecting, setConnecting] = useState<Provider | null>(null)
  const [disconnecting, setDisconnecting] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [modal, setModal] = useState<{ state: ModalState; provider: Provider | null; username?: string; coexistence?: boolean; notes?: string[] }>({
    state: null,
    provider: null,
  })
  const [waError, setWaError] = useState('')
  const [waChooser, setWaChooser] = useState(false)
  const [numberWarning, setNumberWarning] = useState<NumberConflicts | null>(null)
  const [waNotice, setWaNotice] = useState('')
  const [retryingSync, setRetryingSync] = useState(false)

  const waCode = useRef<string | null>(null)
  const waPayload = useRef<{ waba_id?: string; phone_number_id?: string; business_id?: string; coexistence?: boolean } | null>(null)
  const waCompleting = useRef(false)

  useEffect(() => {
    if (accountId) loadConnections()
    else setLoading(false)
  }, [accountId])

  // Escuta as informações da sessão (session info v3) do Embedded Signup,
  // emitidas pela janela do Facebook via postMessage (formato WA_EMBEDDED_SIGNUP).
  useEffect(() => {
    function onFbMessage(event: MessageEvent) {
      if (event.origin !== 'https://www.facebook.com' && event.origin !== 'https://web.facebook.com') return
      if (typeof event.data !== 'string') return
      let data: any
      try {
        data = JSON.parse(event.data)
      } catch {
        return
      }
      if (data?.type !== 'WA_EMBEDDED_SIGNUP') return

      if (data.event === 'CANCEL') {
        // v3 informa em qual etapa o usuário abandonou o fluxo
        if (data.data?.current_step) {
          setWaError(t(`Cadastro cancelado na etapa "${data.data.current_step}". Tente novamente.`, `Signup cancelled at step "${data.data.current_step}". Please try again.`))
        }
        setConnecting(null)
        setModal({ state: null, provider: null })
      } else if (data.event === 'ERROR') {
        setWaError(data.data?.error_message || t('Erro no cadastro do WhatsApp.', 'WhatsApp signup error.'))
        setConnecting(null)
        setModal({ state: null, provider: null })
      } else if (data.event === 'FINISH_ONLY_WABA') {
        // Conta criada sem número de telefone — não dá para enviar mensagens
        setWaError(t(
          'A conta do WhatsApp Business foi criada, mas nenhum número de telefone foi adicionado. Refaça a conexão e adicione um número no fluxo.',
          'The WhatsApp Business account was created, but no phone number was added. Connect again and add a number in the flow.',
        ))
        setConnecting(null)
        setModal({ state: null, provider: null })
      } else if (typeof data.event === 'string' && data.event.startsWith('FINISH')) {
        // FINISH: número novo na API. FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING: número que
        // continua no app do celular (a Meta pode não mandar o phone_number_id; o servidor busca).
        waPayload.current = {
          waba_id: data.data?.waba_id,
          phone_number_id: data.data?.phone_number_id,
          business_id: data.data?.business_id,
          coexistence: data.event === 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING',
        }
        tryCompleteEmbeddedSignup()
      }
    }
    window.addEventListener('message', onFbMessage)
    return () => window.removeEventListener('message', onFbMessage)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function tryCompleteEmbeddedSignup(confirmed = false) {
    if (waCompleting.current) return
    const payload = waPayload.current
    if (!waCode.current || !payload?.waba_id || (!payload.phone_number_id && !payload.coexistence)) return
    waCompleting.current = true
    let waiting = false  // esperando o usuário confirmar: o code da Meta ainda não foi gasto, então não se perde
    try {
      if (!confirmed && payload.phone_number_id) {
        try {
          const { data } = await api.get<NumberConflicts>('/whatsapp/number-check', { params: { phone_number_id: payload.phone_number_id } })
          if (data.needs_confirmation) {
            waiting = true
            setNumberWarning(data)
            setModal({ state: null, provider: null })
            return
          }
        } catch { /* sem a checagem, o servidor ainda barra a troca e pede a confirmação */ }
      }
      const { data } = await api.post<{ replaced_phone: string | null; moved_from: { company: string | null }[] }>(
        '/whatsapp/embedded-signup/complete', {
          code: waCode.current,
          waba_id: payload.waba_id,
          phone_number_id: payload.phone_number_id || null,
          business_id: payload.business_id,
          coexistence: !!payload.coexistence,
          confirm_replace: confirmed,
        })
      const notes: string[] = []
      if (data.replaced_phone) {
        notes.push(t(`O número ${data.replaced_phone} deixou de funcionar nesta conta.`, `The number ${data.replaced_phone} stopped working on this account.`))
      }
      for (const moved of data.moved_from ?? []) {
        notes.push(moved.company
          ? t(`Este número deixou de funcionar em «${moved.company}».`, `This number stopped working on "${moved.company}".`)
          : t('Este número deixou de funcionar em outra empresa que o usava.', 'This number stopped working on another company that used it.'))
      }
      setConnecting(null)
      setModal({ state: 'success', provider: 'whatsapp', coexistence: !!payload.coexistence, notes })
      loadConnections()
    } catch (err: any) {
      const detail = err?.response?.data?.detail
      if (err?.response?.status === 409 && detail?.code === 'confirm_replace' && detail.conflicts) {
        waiting = true
        setNumberWarning(detail.conflicts)
        setModal({ state: null, provider: null })
        return
      }
      setWaError(apiError(err, t('Erro ao finalizar a conexão do WhatsApp.', 'Failed to complete the WhatsApp connection.')))
      setModal({ state: null, provider: null })
    } finally {
      if (!waiting) {
        waCode.current = null
        waPayload.current = null
      }
      waCompleting.current = false
    }
  }

  function confirmNumberWarning() {
    setNumberWarning(null)
    setModal({ state: 'waiting', provider: 'whatsapp' })
    tryCompleteEmbeddedSignup(true)
  }

  function cancelNumberWarning() {
    waCode.current = null
    waPayload.current = null
    setNumberWarning(null)
    setConnecting(null)
    setWaNotice(t('Conexão cancelada: nada foi alterado.', 'Connection canceled: nothing was changed.'))
  }

  interface EmbeddedSignupConfig {
    app_id: string
    config_id: string
    graph_api_version: string
    version: string
    session_info_version: string
    setup: Record<string, any>
  }

  async function handleConnectWhatsApp(mode: WaMode) {
    setWaChooser(false)
    setError('')
    setWaError('')
    setWaNotice('')
    setConnecting('whatsapp')
    try {
      const { data } = await api.get<EmbeddedSignupConfig>('/whatsapp/embedded-signup/config')
      await loadFacebookSdk(data.app_id, data.graph_api_version)

      setModal({ state: 'waiting', provider: 'whatsapp' })
      window.FB.login(
        (response: any) => {
          if (response.authResponse?.code) {
            // Troca o code por token no backend (server-to-server, exige app secret)
            waCode.current = response.authResponse.code
            tryCompleteEmbeddedSignup()
          } else {
            setConnecting(null)
            setModal({ state: null, provider: null })
          }
        },
        {
          config_id: data.config_id,
          response_type: 'code',
          override_default_response_type: true,
          extras: {
            // Preenchimento automático com os dados do tenant (nome, e-mail)
            setup: data.setup ?? {},
            // Coexistência: o número continua no app WhatsApp Business do celular
            featureType: mode === 'app' ? 'whatsapp_business_app_onboarding' : '',
            sessionInfoVersion: data.session_info_version || '3',
            version: data.version || 'v4',
          },
        },
      )
    } catch (err: any) {
      setWaError(apiError(err, t('Embedded Signup não configurado.', 'Embedded Signup is not configured.')))
      setConnecting(null)
      setModal({ state: null, provider: null })
    }
  }

  useEffect(() => {
    // Recebe mensagem do popup OAuth quando conectar com sucesso
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      if (event.data?.type === 'OAUTH_SUCCESS' && event.data?.provider === 'instagram') {
        setConnecting(null)
        setModal({ state: 'success', provider: 'instagram', username: event.data.username || '' })
        loadConnections()
      } else if (event.data?.type === 'OAUTH_ERROR') {
        setConnecting(null)
        setModal({ state: null, provider: null })
        setError(`${t('A conexão não foi concluída', 'The connection was not completed')}: ${event.data.error || ''}`)
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  async function loadConnections() {
    try {
      const res = await api.get<Connection[]>('/auth/meta/connections')
      setConnections(res.data)
    } catch {
      setError(t('Erro ao carregar conexões.', 'Failed to load connections.'))
    } finally {
      setLoading(false)
    }
  }

  async function handleConnect(provider: Provider) {
    if (provider === 'whatsapp') {
      setWaChooser(true)
      return
    }

    const tid = localStorage.getItem('tenant_id')
    if (!tid) {
      setError(t('Conta não identificada. Faça login primeiro.', 'Account not identified. Please sign in first.'))
      return
    }
    setError('')
    setConnecting(provider)
    setModal({ state: 'waiting', provider })

    try {
      const endpoint = provider === 'instagram' ? '/auth/instagram/start' : '/auth/meta/start'
      const params: Record<string, string> = provider === 'instagram' ? {} : { provider }
      const res = await api.get<{ auth_url: string }>(endpoint, { params })

      if (!res.data.auth_url) {
        setError(t('Erro ao obter URL de autenticação.', 'Failed to get the authorization URL.'))
        setConnecting(null)
        setModal({ state: null, provider: null })
        return
      }

      const w = 520, h = 700
      const left = Math.round((window.screen.width - w) / 2)
      const top = Math.round((window.screen.height - h) / 2)
      const popup = window.open(
        res.data.auth_url,
        'oauth_popup',
        `width=${w},height=${h},left=${left},top=${top},toolbar=no,menubar=no,scrollbars=yes`,
      )

      if (!popup) {
        window.location.href = res.data.auth_url
        return
      }

      const onMessage = (event: MessageEvent) => {
        if (event.origin !== window.location.origin) return
        if (event.data?.type === 'OAUTH_SUCCESS') {
          cleanup()
          setConnecting(null)
          setModal({ state: 'success', provider, username: event.data.username || '' })
          loadConnections()
        }
      }
      const pollTimer = setInterval(() => {
        if (popup.closed) {
          cleanup()
          setConnecting(null)
          setModal(prev => prev.state === 'waiting' ? { state: null, provider: null } : prev)
        }
      }, 500)
      const cleanup = () => {
        clearInterval(pollTimer)
        window.removeEventListener('message', onMessage)
      }
      window.addEventListener('message', onMessage)
    } catch {
      setError(t('Erro de conexão com o servidor.', 'Could not reach the server.'))
      setConnecting(null)
      setModal({ state: null, provider: null })
    }
  }

  async function retrySync() {
    setRetryingSync(true)
    setWaError('')
    try {
      await api.post('/whatsapp/coexistence/sync')
      await loadConnections()
    } catch (err: any) {
      setWaError(apiError(err, t('Não foi possível pedir a cópia de novo.', 'Could not request the copy again.')))
    } finally {
      setRetryingSync(false)
    }
  }

  // Enquanto a Meta manda as conversas antigas, atualiza o progresso
  const syncRunning = connections.some(c => c.coexistence && c.status === 'active' && c.sync?.history === 'running')
  useEffect(() => {
    if (!syncRunning) return
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible') loadConnections()
    }, 15000)
    return () => window.clearInterval(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncRunning])

  async function handleDisconnect(connection: Connection) {
    const label = PROVIDERS.find(p => p.key === connection.provider)?.label
    if (!confirm(connection.coexistence ? t(
      'Desconectar o WhatsApp do Prospecta? O número continua no app do celular. Para encerrar a ligação com a Meta também no app, vá em Configurações > Conta > Plataforma Business > Desconectar.',
      'Disconnect WhatsApp from Prospecta? The number stays on the phone app. To also end the Meta link in the app, go to Settings > Account > Business Platform > Disconnect.',
    ) : t(
      `Desconectar ${label}? O acesso será revogado na Meta e o token apagado.`,
      `Disconnect ${label}? Access will be revoked at Meta and the token deleted.`,
    ))) return
    setDisconnecting(connection.id)
    setError('')
    try {
      await api.delete(`/auth/meta/connections/${connection.id}`)
      setConnections(prev => prev.filter(c => c.id !== connection.id))
    } catch {
      setError(t('Erro ao desconectar. Tente novamente.', 'Failed to disconnect. Please try again.'))
    } finally {
      setDisconnecting(null)
    }
  }

  function getConnection(provider: Provider): Connection | undefined {
    return connections.find(c => c.provider === provider)
  }

  function closeModal() {
    setModal({ state: null, provider: null })
  }

  if (!accountId) {
    return (
      <div>
        <h2 className="text-2xl font-bold text-ink mb-6">{t('Conexões Meta', 'Meta Connections')}</h2>
        <div className="bg-card rounded-xl border border-white/[0.06] p-8 max-w-lg text-center">
          <p className="text-ink-4 text-sm">{t('Complete o onboarding para conectar suas contas.', 'Complete onboarding to connect your accounts.')}</p>
        </div>
      </div>
    )
  }

  const token = localStorage.getItem('access_token')
  if (!token) {
    return (
      <div>
        <h2 className="text-2xl font-bold text-ink mb-6">{t('Conexões Meta', 'Meta Connections')}</h2>
        <div className="bg-card rounded-xl border border-white/[0.06] p-8 max-w-lg text-center">
          <p className="text-ink-4 text-sm">{t('Faça login primeiro para conectar suas contas.', 'Sign in first to connect your accounts.')}</p>
        </div>
      </div>
    )
  }

  return (
    <div>
      <h2 className="text-2xl font-bold text-ink mb-2">{t('Conexões Meta', 'Meta Connections')}</h2>
      <HelpLink section="conexoes" className="mb-3" />
      <p className="text-ink-4 text-sm mb-6 max-w-2xl">
        {t(
          'Conecte suas contas do Instagram, WhatsApp e Meta Ads. Você pode desconectar a qualquer momento.',
          'Connect your Instagram, WhatsApp and Meta Ads accounts. You can disconnect at any time.',
        )}
      </p>

      {error && (
        <div className="mb-4 bg-red-900/20 border border-red-500/20 text-red-400 text-sm rounded-lg px-4 py-3">
          {error}
        </div>
      )}
      {waError && (
        <div className="mb-4 bg-red-900/20 border border-red-500/20 text-red-400 text-sm rounded-lg px-4 py-3">
          {waError}
        </div>
      )}
      {waNotice && (
        <div className="mb-4 bg-indigo-900/20 border border-indigo-500/20 text-indigo-200 text-sm rounded-lg px-4 py-3">
          {waNotice}
        </div>
      )}

      {loading ? (
        <div className="text-ink-4 text-sm">{t('Carregando conexões...', 'Loading connections...')}</div>
      ) : (
        <div className="grid gap-4 max-w-2xl">
          {PROVIDERS.map(({ key, label, icon, description }) => {
            const conn = getConnection(key)
            const isConnected = conn?.status === 'active'
            const needsAction = conn && conn.status !== 'active'

            return (
              <div key={key} className="bg-card rounded-xl border border-white/[0.06] p-6">
              <div className="flex flex-wrap sm:flex-nowrap items-center gap-4">
                <div className="w-12 h-12 rounded-full bg-indigo-500/10 flex items-center justify-center text-2xl flex-shrink-0">
                  {icon}
                </div>

                <div className="flex-1 min-w-0 max-sm:basis-[calc(100%-4rem)]">
                  <div className="flex flex-wrap items-center gap-x-2">
                    <h3 className="text-ink font-semibold text-sm">{label}</h3>
                    {conn && (
                      <span className={`text-xs font-medium ${STATUS_COLOR[conn.status]}`}>
                        • {statusLabel(conn.status, t)}
                      </span>
                    )}
                  </div>
                  <p className="text-ink-4 text-xs mt-0.5">{description}</p>
                  {conn && isConnected && connectionDetail(conn, t) && (
                    <p className="text-emerald-400/80 text-xs mt-1 truncate">{connectionDetail(conn, t)}</p>
                  )}
                  {conn?.expires_at && (
                    <p className="text-ink-5 text-xs mt-1">
                      {t('Expira em', 'Expires on')}: {new Date(conn.expires_at).toLocaleDateString(locale)}
                    </p>
                  )}
                </div>

                <div className="flex gap-2 flex-shrink-0 max-sm:w-full max-sm:justify-end">
                  {isConnected && key === 'whatsapp' && !conn.coexistence && (
                    <button
                      onClick={() => { setShowRegister(true); setRegisterMsg(null); setPin('') }}
                      title={t('Necessário uma vez antes do primeiro envio (erro 133010)', 'Required once before the first send (error 133010)')}
                      className="px-3 py-1.5 bg-white/[0.05] border border-white/[0.1] text-ink-2 rounded-lg text-xs font-medium hover:bg-white/[0.09] transition-colors"
                    >
                      {t('Registrar número', 'Register number')}
                    </button>
                  )}
                  {isConnected ? (
                    <button
                      onClick={() => handleDisconnect(conn)}
                      disabled={disconnecting === conn.id}
                      className="px-3 py-1.5 bg-red-900/20 text-red-400 rounded-lg text-xs font-medium hover:bg-red-900/40 transition-colors disabled:opacity-50"
                    >
                      {disconnecting === conn.id ? t('Removendo...', 'Removing...') : t('Desconectar', 'Disconnect')}
                    </button>
                  ) : (
                    <button
                      onClick={() => handleConnect(key)}
                      disabled={connecting === key}
                      className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-600/50 text-white rounded-lg text-xs font-semibold transition-colors"
                    >
                      {connecting === key ? t('Aguardando...', 'Waiting...') : needsAction ? t('Reconectar', 'Reconnect') : t('Conectar', 'Connect')}
                    </button>
                  )}
                </div>
              </div>
              {key === 'whatsapp' && conn?.status === 'revoked' && conn.sync?.disconnected && (
                <p className="mt-3 text-xs text-amber-300">
                  {t(
                    'O número foi desconectado pelo app do celular ou pela Meta (por exemplo, o app ficou mais de 14 dias sem abrir). Conecte de novo para voltar a receber as mensagens aqui.',
                    'The number was disconnected from the phone app or by Meta (for example, the app went more than 14 days without being opened). Connect again to receive messages here.',
                  )}
                </p>
              )}
              {key === 'whatsapp' && isConnected && conn.coexistence && (
                <CoexistenceStatus conn={conn} onRetry={retrySync} retrying={retryingSync} />
              )}
              {key === 'whatsapp' && isConnected && (
                <p className="mt-3 text-[11px] text-ink-5">
                  {t(
                    'Cada conta usa 1 número de WhatsApp. Para ter outro número, mesmo da mesma BM da Meta, conecte-o em outra subconta: a agência entra nela em Empresas clientes → Acessar e conecta aqui, em Conexões.',
                    'Each account uses 1 WhatsApp number. To have another number, even from the same Meta BM, connect it on another sub-account: the agency opens it in Client businesses → Open and connects it here, in Connections.',
                  )}
                </p>
              )}
              {key === 'whatsapp' && <BusinessVerificationNotice />}
              {key === 'whatsapp' && isConnected && !conn.coexistence && <CallingSettingsPanel />}
              </div>
            )
          })}
        </div>
      )}

      {/* Modal: registrar número na Cloud API */}
      {showRegister && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/60 backdrop-blur-sm px-4">
          <form onSubmit={handleRegister} className="bg-card border border-white/[0.08] rounded-2xl w-full max-w-sm p-6 space-y-4">
            <h3 className="text-ink font-semibold text-base">{t('Registrar número na Cloud API', 'Register number on the Cloud API')}</h3>
            <p className="text-ink-3 text-xs leading-relaxed">
              {t(
                'Necessário uma vez para o número enviar mensagens pela API (sem isso a Meta retorna o erro 133010). Escolha um PIN de 6 dígitos: ele vira o PIN da verificação em duas etapas do número. Se o número já tiver um PIN, use o mesmo. Guarde esse PIN.',
                'Required once so the number can send messages through the API (without it Meta returns error 133010). Choose a 6-digit PIN: it becomes the number\'s two-step verification PIN. If the number already has a PIN, use the same one. Keep this PIN safe.',
              )}
            </p>
            <input
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 6))}
              inputMode="numeric"
              autoFocus
              placeholder="000000"
              className="w-full px-3 py-2.5 bg-field border border-white/[0.08] text-ink text-center tracking-[0.4em] text-lg rounded-lg focus:border-indigo-500 focus:outline-none"
            />
            {registerMsg && (
              <p className={`text-xs ${registerMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>{registerMsg.text}</p>
            )}
            <div className="flex gap-2">
              <button type="button" onClick={() => setShowRegister(false)} className="flex-1 py-2.5 border border-white/[0.08] text-ink-3 hover:text-white text-sm rounded-lg">
                {registerMsg?.ok ? t('Fechar', 'Close') : t('Cancelar', 'Cancel')}
              </button>
              {!registerMsg?.ok && (
                <button type="submit" disabled={registering || pin.length !== 6} className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg">
                  {registering ? t('Registrando…', 'Registering…') : t('Registrar', 'Register')}
                </button>
              )}
            </div>
          </form>
        </div>
      )}

      {waChooser && <WhatsAppModeDialog onPick={handleConnectWhatsApp} onClose={() => setWaChooser(false)} />}

      {numberWarning && (
        <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/60 backdrop-blur-sm px-4">
          <div role="alertdialog" aria-labelledby="number-warning-title" className="bg-card border border-amber-500/30 rounded-2xl w-full max-w-md p-6 space-y-4">
            <h3 id="number-warning-title" className="text-ink font-semibold text-base">
              {t('Confirme antes de conectar este número', 'Confirm before connecting this number')}
            </h3>
            <div className="space-y-2 text-sm text-ink-3">
              {numberWarning.own && numberWarning.own.status === 'active' && !numberWarning.own.same_number && (
                <p>{t(
                  `Esta conta já usa o número ${numberWarning.own.phone_number ?? ''}. Ele vai deixar de funcionar aqui e será trocado por este.`,
                  `This account already uses the number ${numberWarning.own.phone_number ?? ''}. It will stop working here and be replaced by this one.`,
                )}</p>
              )}
              {numberWarning.elsewhere.map((other, i) => (
                <p key={i}>{other.company
                  ? t(`Este número está conectado em «${other.company}», da mesma agência. Ele vai deixar de funcionar lá e passar a funcionar aqui.`,
                      `This number is connected on "${other.company}", from the same agency. It will stop working there and start working here.`)
                  : t('Este número está conectado em outra empresa do Prospecta. Ele vai deixar de funcionar lá e passar a funcionar aqui.',
                      'This number is connected on another Prospecta company. It will stop working there and start working here.')}</p>
              ))}
              <p className="text-xs text-ink-4">
                {t('Cada conta usa 1 número. Se queria um número para cada empresa, cancele, escolha o número certo na janela da Meta ou conecte-o na subconta dele.',
                   'Each account uses 1 number. If you wanted one number per company, cancel, pick the right number in Meta\'s window or connect it on its own sub-account.')}
              </p>
            </div>
            <div className="flex gap-2">
              <button autoFocus onClick={cancelNumberWarning} className="flex-1 py-2.5 border border-white/[0.08] text-ink-2 hover:text-white text-sm rounded-lg">
                {t('Cancelar', 'Cancel')}
              </button>
              <button onClick={confirmNumberWarning} className="flex-1 py-2.5 bg-amber-600 hover:bg-amber-500 text-white text-sm font-semibold rounded-lg">
                {t('Conectar mesmo assim', 'Connect anyway')}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal de conexão OAuth / Embedded Signup */}
      {modal.state !== null && modal.provider && (() => {
        const isWa = modal.provider === 'whatsapp'
        const gradient = isWa
          ? 'from-[#25d366] to-[#128c7e]'
          : 'from-[#f09433] via-[#dc2743] to-[#bc1888]'
        const gradientBar = isWa
          ? 'from-[#25d366] to-[#128c7e]'
          : 'from-[#f09433] via-[#e6683c] via-[#dc2743] via-[#cc2366] to-[#bc1888]'
        const icon = PROVIDERS.find(p => p.key === modal.provider)?.icon ?? '🔗'
        const label = PROVIDERS.find(p => p.key === modal.provider)?.label ?? modal.provider

        return (
          <div className="fixed inset-0 z-50 flex items-center justify-center max-lg:[align-items:safe_center] max-lg:overflow-y-auto max-lg:py-4 bg-black/60 backdrop-blur-sm">
            <div className="bg-card border border-white/[0.08] rounded-2xl w-full max-w-sm mx-4 overflow-hidden shadow-2xl">
              <div className={`h-1.5 bg-gradient-to-r ${gradientBar}`} />

              <div className="p-8 flex flex-col items-center text-center">
                {modal.state === 'waiting' ? (
                  <>
                    <div className={`w-16 h-16 rounded-2xl bg-gradient-to-br ${gradient} flex items-center justify-center mb-5 shadow-lg`}>
                      <span className="text-3xl">{icon}</span>
                    </div>
                    <h3 className="text-ink font-semibold text-base mb-2">{t('Conectando', 'Connecting')} {label}</h3>
                    <p className="text-ink-4 text-sm mb-6">
                      {isWa
                        ? t('Complete o cadastro na janela do Facebook que abriu. Aguardando...', 'Complete the signup in the Facebook window that opened. Waiting...')
                        : t(`Autorize o acesso na janela do ${label} que abriu. Aguardando...`, `Authorize access in the ${label} window that opened. Waiting...`)}
                    </p>
                    <div className="flex gap-1.5 mb-6">
                      {[0, 1, 2].map(i => (
                        <div
                          key={i}
                          className="w-2 h-2 rounded-full bg-indigo-500 animate-bounce"
                          style={{ animationDelay: `${i * 0.15}s` }}
                        />
                      ))}
                    </div>
                    <button
                      onClick={closeModal}
                      className="text-ink-5 text-xs hover:text-ink-4 transition-colors"
                    >
                      {t('Cancelar', 'Cancel')}
                    </button>
                  </>
                ) : (
                  <>
                    <div className={`w-16 h-16 rounded-2xl bg-gradient-to-br ${gradient} flex items-center justify-center mb-5 shadow-lg`}>
                      <span className="text-3xl">{icon}</span>
                    </div>
                    <div className="w-8 h-8 rounded-full bg-green-500 flex items-center justify-center -mt-10 ml-10 mb-3 border-2 border-card">
                      <svg className="w-4 h-4 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={3}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                      </svg>
                    </div>
                    <h3 className="text-ink font-semibold text-base mb-1">{label} {t('conectado!', 'connected!')}</h3>
                    {modal.username && (
                      <p className="text-indigo-400 text-sm font-medium mb-1">@{modal.username}</p>
                    )}
                    <p className="text-ink-4 text-xs mb-6">
                      {isWa && modal.coexistence
                        ? t(
                          'Seu número continua no app do celular e agora aparece também aqui. Estamos copiando suas conversas e contatos: deixe o WhatsApp Business aberto no celular por alguns minutos.',
                          'Your number stays on the phone app and now also shows up here. We are copying your chats and contacts: keep WhatsApp Business open on your phone for a few minutes.',
                        )
                        : isWa
                        ? t('Seu número está pronto para enviar e receber mensagens.', 'Your number is ready to send and receive messages.')
                        : modal.provider === 'ads'
                          ? t('Sua conta de anúncios está pronta para criar e acompanhar campanhas.', 'Your ad account is ready to create and track campaigns.')
                          : t('Sua conta está pronta para Direct, comentários e publicações.', 'Your account is ready for Direct messages, comments and posts.')}
                    </p>
                    {modal.notes?.map((note, i) => (
                      <p key={i} className="text-amber-300 text-xs mb-3 -mt-3">{note}</p>
                    ))}
                    <button
                      onClick={closeModal}
                      className="w-full py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-xl text-sm font-semibold transition-colors"
                    >
                      {t('Fechar', 'Close')}
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        )
      })()}
    </div>
  )
}
