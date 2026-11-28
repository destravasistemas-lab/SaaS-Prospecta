import { useEffect, useRef } from 'react'

/**
 * Confere um pagamento em aberto sem martelar a API: a cada 15 s enquanto a aba está visível,
 * e na hora em que a pessoa volta para a aba (por exemplo, depois de pagar na página do Asaas).
 * O webhook do Asaas é o caminho principal; isto só atualiza a tela.
 */
export function usePaymentPoll(check: () => unknown, active: boolean, every = 15000) {
  const ref = useRef(check)
  ref.current = check
  useEffect(() => {
    if (!active) return
    let last = 0
    const run = () => {
      if (document.visibilityState !== 'visible' || Date.now() - last < 3000) return
      last = Date.now()
      ref.current()
    }
    const id = window.setInterval(run, every)
    window.addEventListener('focus', run)
    document.addEventListener('visibilitychange', run)
    return () => {
      window.clearInterval(id)
      window.removeEventListener('focus', run)
      document.removeEventListener('visibilitychange', run)
    }
  }, [active, every])
}

/**
 * Abre a aba no próprio clique (depois de esperar a API o navegador bloquearia o pop-up)
 * e leva para a página de pagamento do Asaas quando o link chega. Sem link, fecha a aba.
 */
export function reserveTab(waitingText: string) {
  const tab = window.open('', '_blank')
  if (tab) {
    try {
      tab.document.title = waitingText
      tab.document.body.innerHTML = `<p style="font-family:system-ui,sans-serif;padding:24px;color:#555">${waitingText}</p>`
    } catch { /* aba sem acesso ao documento: segue em branco */ }
  }
  return {
    /** true quando a página do Asaas abriu na aba nova */
    go(url: string | null | undefined): boolean {
      if (!tab) return false
      if (!url) { tab.close(); return false }
      tab.opener = null
      tab.location.href = url
      return true
    },
  }
}
