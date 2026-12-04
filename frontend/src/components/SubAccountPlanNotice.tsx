import { Building2 } from 'lucide-react'
import { useI18n } from '../i18n'
import { useMe } from './MeContext'

/** Tela de Planos de uma subconta: o plano e o pagamento são da agência, então não mostra preços nem compra. */
export default function SubAccountPlanNotice() {
  const { t, locale } = useI18n()
  const b = useMe()?.billing
  const until = b?.until ? new Date(b.until).toLocaleDateString(locale) : ''

  let status = t('O acesso desta empresa está ativo.', 'This company has active access.')
  let tone = 'text-emerald-400'
  if (b?.status === 'blocked') {
    status = t('O acesso desta empresa está pausado.', "This company's access is paused.")
    tone = 'text-red-400'
  } else if (b?.status === 'past_due') {
    status = t(`O pagamento desta empresa está em atraso. O acesso continua até ${until}.`, `This company's payment is overdue. Access continues until ${until}.`)
    tone = 'text-amber-400'
  } else if (b?.status === 'canceled') {
    status = t(`A assinatura desta empresa foi cancelada. O acesso vai até ${until}.`, `This company's subscription was canceled. Access lasts until ${until}.`)
    tone = 'text-amber-400'
  }

  return (
    <div>
      <h2 className="text-2xl font-semibold text-white mb-6">{t('Plano e pagamento', 'Plan and payment')}</h2>
      <div className="bg-card rounded-xl border border-white/[0.06] p-6 max-w-lg">
        <div className="flex items-start gap-4">
          <div className="w-12 h-12 rounded-full bg-indigo-500/10 flex items-center justify-center flex-shrink-0">
            <Building2 size={22} className="text-indigo-300" />
          </div>
          <div className="min-w-0">
            <p className="text-ink font-semibold text-sm">
              {t('O plano e o pagamento desta empresa são cuidados pela sua agência.', "This company's plan and payment are handled by your agency.")}
            </p>
            <p className="text-ink-4 text-xs mt-1.5">
              {t(
                'Para mais usuários, mais atendimentos de IA, outros módulos ou qualquer dúvida sobre a cobrança, fale com a agência.',
                'For more users, more AI conversations, other modules or any billing question, talk to your agency.',
              )}
            </p>
            <p className={`text-xs font-medium mt-3 ${tone}`}>{status}</p>
          </div>
        </div>
      </div>
    </div>
  )
}
