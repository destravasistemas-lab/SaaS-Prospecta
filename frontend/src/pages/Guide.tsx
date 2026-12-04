import { useEffect, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  Rocket, Link2, MessageSquare, FileText, UserCheck, Send, Repeat, Bot, Camera, Zap,
  Inbox, Users, Megaphone, Building2, Shield, LifeBuoy, ExternalLink, ArrowRight, Phone, Smartphone,
  LayoutDashboard, Settings, CreditCard,
  type LucideIcon,
} from 'lucide-react'
import { BRANDING } from '../config/branding'
import { useI18n, LanguageToggle } from '../i18n'
import LegalEntity from '../components/LegalEntity'
import { useCalls } from '../components/CallProvider'
import { useMe } from '../components/MeContext'
import BrandMark from '../components/BrandMark'

type T = (pt: string, en: string) => string

interface Section {
  id: string
  icon: LucideIcon
  title: string
  route?: string
  routeLabel?: string
  intro: string
  steps?: string[]
  rules?: string[]
  tips?: string[]
  links?: { label: string; url: string }[]
}

interface Group {
  title: string
  sections: Section[]
}

function groups(t: T, callingOn: boolean, superAdmin: boolean): Group[] {
  return [
    {
      title: t('Comece aqui', 'Start here'),
      sections: [
        {
          id: 'primeiros-passos',
          icon: Rocket,
          title: t('Primeiros passos', 'Getting started'),
          route: '/app',
          routeLabel: 'Dashboard',
          intro: t(
            `O ${BRANDING.name} reúne num só lugar o atendimento do WhatsApp e do Instagram, os leads e as campanhas da Meta. O Dashboard resume anúncios, Instagram, custos do WhatsApp e leads.`,
            `${BRANDING.name} brings WhatsApp and Instagram customer service, leads and Meta campaigns together. The Dashboard summarizes ads, Instagram, WhatsApp costs and leads.`,
          ),
          steps: [
            t('Crie a conta em Entrar → Criar conta e escolha Autônomo (um negócio) ou Agência (vários clientes).', 'Create your account at Sign in → Sign up and choose Business (one company) or Agency (several clients).'),
            t('Em Conexões Meta, conecte o que for usar: WhatsApp, Instagram e Meta Ads.', 'In Meta Connections, connect what you will use: WhatsApp, Instagram and Meta Ads.'),
            t('Em Templates, sincronize ou crie seus templates do WhatsApp.', 'In Templates, sync or create your WhatsApp templates.'),
            t('Em Equipe, adicione as pessoas e defina o que cada uma acessa.', 'In Team, add people and set what each one can access.'),
            t('Ligue o que quiser automatizar: palavra-chave no Instagram, assistente de IA e follow-up.', 'Turn on what you want to automate: Instagram keywords, the AI assistant and follow-ups.'),
          ],
          tips: [t('Troque o idioma (PT/EN/ES) no rodapé do menu ou em Configurações.', 'Switch the language (PT/EN/ES) at the bottom of the menu or in Settings.')],
        },
        {
          id: 'inicio',
          icon: LayoutDashboard,
          title: t('Tela Início', 'Home screen'),
          route: '/app',
          routeLabel: t('Abrir Início', 'Open Home'),
          intro: t(
            'O Início resume a sua operação do mês. Cada bloco só mostra números depois que a conexão correspondente estiver ativa.',
            'Home summarizes your month. Each block only shows numbers once the matching connection is active.',
          ),
          steps: [
            t('Comece por aqui: os quatro passos para começar (Instagram, WhatsApp, conta de anúncios e primeira automação). Cada passo feito fica riscado e o quadro some quando tudo estiver pronto.', 'Start here: the four steps to get going (Instagram, WhatsApp, ad account and first automation). Each finished step is crossed out and the box disappears once everything is done.'),
            t('Anúncios: investimento, impressões, cliques, CTR, CPM e ROAS da conta de anúncios conectada.', 'Ads: spend, impressions, clicks, CTR, CPM and ROAS of the connected ad account.'),
            t('Instagram: posts dos últimos 30 dias, alcance, engajamento médio e variação de seguidores.', 'Instagram: posts from the last 30 days, reach, average engagement and follower change.'),
            t('WhatsApp: custo estimado do mês por categoria de template (marketing, utilidade e autenticação). São valores de referência; quem cobra é a Meta.', 'WhatsApp: estimated cost this month by template category (marketing, utility and authentication). These are reference values; Meta does the billing.'),
            t('Clientes: total de clientes, novos nos últimos 30 dias, leads captados e taxa de conversão (clientes ÷ leads).', 'Customers: total customers, new in the last 30 days, captured leads and conversion rate (customers ÷ leads).'),
            t('Faturamento: total, últimos 30 dias, ticket médio e receita projetada (últimos 30 dias × 12). Os valores vêm do botão "Fechou venda".', 'Revenue: total, last 30 days, average ticket and projected revenue (last 30 days × 12). The values come from the "Closed sale" button.'),
          ],
          tips: [
            t('Lead vira cliente quando você registra uma venda nele, na conversa do WhatsApp ou em Leads.', 'A lead becomes a customer when you record a sale on it, in the WhatsApp conversation or in Leads.'),
          ],
        },
        {
          id: 'conexoes',
          icon: Link2,
          title: t('Conexões Meta', 'Meta Connections'),
          route: '/app/conexao',
          routeLabel: t('Abrir Conexões Meta', 'Open Meta Connections'),
          intro: t(
            'Você autoriza o acesso às suas contas pelo login oficial da Meta. Nenhuma senha é compartilhada com o sistema, e a própria Meta mostra as permissões antes de você aceitar.',
            "You authorize access to your accounts through Meta's official login. No password is shared with the system, and Meta itself shows the permissions before you accept.",
          ),
          steps: [
            t('WhatsApp: clique em Conectar e escolha como conectar. "Já uso o WhatsApp Business no celular" mantém o número no app do celular e mostra as conversas aqui também. "Número novo" é para um número que vai funcionar só pelo Prospecta.', 'WhatsApp: click Connect and choose how to connect. "I already use WhatsApp Business on my phone" keeps the number on the phone app and shows the conversations here too. "New number" is for a number that will work only through Prospecta.'),
            t('No número que continua no celular, a Meta manda uma mensagem no app WhatsApp Business: toque em Conectar, permita compartilhar o histórico e deixe o app aberto alguns minutos enquanto as conversas dos últimos 6 meses são copiadas.', 'For a number that stays on the phone, Meta sends a message in the WhatsApp Business app: tap Connect, allow history sharing and keep the app open for a few minutes while conversations from the last 6 months are copied.'),
            t('Com número novo, depois de conectar clique em Registrar número e escolha um PIN de 6 dígitos. Isso é feito uma vez só, e sem isso a Meta recusa os envios.', 'With a new number, after connecting click Register number and choose a 6-digit PIN. You only do this once, and without it Meta rejects sends.'),
            t('Cada conta usa 1 número de WhatsApp. Para ter um número por empresa, mesmo todos da mesma BM da Meta, a agência entra em cada subconta (Empresas clientes → Acessar) e conecta o número dela em Conexões.', 'Each account uses 1 WhatsApp number. To have one number per business, even all from the same Meta BM, the agency opens each sub-account (Client businesses → Open) and connects its number in Connections.'),
            t('Instagram: clique em Conectar e entre com a conta profissional.', 'Instagram: click Connect and log in with the professional account.'),
            t('Meta Ads: clique em Conectar, entre no Facebook e autorize a conta de anúncios e a Página.', 'Meta Ads: click Connect, log in to Facebook and authorize the ad account and Page.'),
            t('Para remover, clique em Desconectar: o acesso é revogado na Meta e o token é apagado.', 'To remove, click Disconnect: access is revoked at Meta and the token is deleted.'),
          ],
          rules: [
            t('O Instagram precisa ser conta profissional (Empresa ou Criador).', 'Instagram must be a professional account (Business or Creator).'),
            t('Sem verificar a empresa no Meta Business, o WhatsApp funciona com limite: mensagens iniciadas pela empresa chegam a até 250 contatos diferentes por dia (somando todos os números do portfólio), e o portfólio tem até 2 números. Verificada, a Meta confere a qualidade e sobe para 2.000 por dia e 20 números; depois sobe sozinho (10 mil, 100 mil, ilimitado) com boa qualidade e uso de pelo menos metade do limite.', 'Without verifying your business in Meta Business, WhatsApp works with limits: messages your business starts reach up to 250 different contacts a day (across all numbers in the portfolio), and the portfolio has up to 2 numbers. Once verified, Meta checks quality and raises it to 2,000 a day and 20 numbers; after that it rises by itself (10K, 100K, unlimited) with good quality and using at least half the limit.'),
            t('Tokens expiram. Se o status mostrar "Expirado", clique em Reconectar.', 'Tokens expire. If the status says "Expired", click Reconnect.'),
            t('Um número só funciona em uma empresa por vez. Se você conectar um número que já está em outra empresa, ou trocar o número da conta, o sistema avisa antes e pede a confirmação; o número antigo deixa de funcionar. A Meta limita a 2 números por portfólio até a empresa ser verificada.', 'A number only works on one business at a time. If you connect a number that is already on another business, or change the account number, the system warns you first and asks for confirmation; the old number stops working. Meta limits a portfolio to 2 numbers until the business is verified.'),
            t('Número que continua no celular: o que você responde pelo app aparece no chat como "pelo celular" e pausa a IA naquela conversa. Grupos não são copiados, ligações continuam só pelo celular e o envio fica limitado a 20 mensagens por segundo. Se o app ficar 14 dias sem abrir, a Meta desconecta.', 'Number that stays on the phone: what you reply from the app shows in the chat as "from phone" and pauses the AI in that conversation. Groups are not copied, calls keep working only on the phone and sending is limited to 20 messages per second. If the app goes 14 days without being opened, Meta disconnects it.'),
          ],
          links: [
            { label: t('Cadastro Incorporado do WhatsApp (Meta)', 'WhatsApp Embedded Signup (Meta)'), url: 'https://developers.facebook.com/docs/whatsapp/embedded-signup' },
            { label: t('WhatsApp Business no celular e na API ao mesmo tempo (Meta)', 'WhatsApp Business app and API at the same time (Meta)'), url: 'https://developers.facebook.com/docs/whatsapp/embedded-signup/custom-flows/onboarding-business-app-users' },
            { label: t('Como verificar a empresa na Meta', 'How to verify your business with Meta'), url: 'https://www.facebook.com/business/help/2058515294227817' },
            { label: t('API do Instagram com login do Instagram', 'Instagram API with Instagram Login'), url: 'https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login' },
          ],
        },
      ],
    },
    {
      title: t('Atendimento no WhatsApp', 'WhatsApp customer service'),
      sections: [
        {
          id: 'whatsapp',
          icon: MessageSquare,
          title: t('Caixa de entrada', 'Inbox'),
          route: '/app/whatsapp',
          routeLabel: t('Abrir WhatsApp', 'Open WhatsApp'),
          intro: t(
            'Todas as conversas do número conectado, em três filas: Bot (o robô está atendendo), Espera (aguardando uma pessoa) e Minhas (as que você assumiu).',
            'All conversations of the connected number, in three queues: Bot (the bot is handling it), Waiting (waiting for a person) and Mine (the ones you took over).',
          ),
          steps: [
            t('Abra uma conversa. Ela é marcada como lida, e o cliente vê os dois tiques azuis.', 'Open a conversation. It is marked as read, and the customer sees the blue ticks.'),
            t('Clique em Assumir para trazer a conversa para você. O bot é desligado nela.', 'Click Take over to bring the conversation to you. The bot is turned off for it.'),
            t('Bot ON/OFF liga ou desliga as respostas automáticas (palavra-chave e IA) só naquela conversa.', 'Bot ON/OFF turns automatic replies (keywords and AI) on or off for that conversation only.'),
            t('Passe o mouse numa mensagem (no celular, toque nela) para Responder citando ou Reagir com emoji.', 'Hover a message (on a phone, tap it) to Reply with a quote or React with an emoji.'),
            t('Use o clipe para enviar imagem, vídeo, áudio ou documento, e o ícone de lista para mensagens com botões ou menu.', 'Use the clip to send an image, video, audio or document, and the list icon for messages with buttons or a menu.'),
          ],
          rules: [
            t('Janela de 24h: mensagem livre só até 24h depois da última mensagem do cliente. O cabeçalho da conversa mostra o tempo restante.', "24-hour window: free-form messages only up to 24h after the customer's last message. The conversation header shows the time left."),
            t('Fora da janela, só template aprovado, e só para contatos com opt-in (veja Consentimento).', 'Outside the window, only approved templates, and only to opted-in contacts (see Consent).'),
            t('Limites de mídia: imagem 5 MB, áudio e vídeo 16 MB, documento 100 MB.', 'Media limits: image 5 MB, audio and video 16 MB, document 100 MB.'),
          ],
          links: [
            { label: t('Política de Mensagens do WhatsApp Business', 'WhatsApp Business Messaging Policy'), url: 'https://www.whatsapp.com/legal/business-policy' },
            { label: t('WhatsApp Cloud API (documentação)', 'WhatsApp Cloud API (docs)'), url: 'https://developers.facebook.com/docs/whatsapp/cloud-api' },
          ],
        },
        ...(callingOn ? [{
          id: 'ligacoes',
          icon: Phone,
          title: t('Ligações', 'Calls'),
          route: '/app/conexao',
          routeLabel: t('Abrir Conexões Meta', 'Open Meta Connections'),
          intro: t(
            'O cliente liga pelo WhatsApp e você atende no navegador, ou você liga para ele, com o microfone do computador ou do celular. O áudio não é gravado.',
            'The customer calls on WhatsApp and you answer in the browser, or you call them, with your computer or phone microphone. The audio is not recorded.',
          ),
          steps: [
            t('Um admin liga "Receber ligações" em Conexões Meta → WhatsApp. O horário de atendimento é opcional.', 'An admin turns on "Receive calls" in Meta Connections → WhatsApp. Call hours are optional.'),
            t('Quando alguém liga, toca para quem tem acesso ao WhatsApp, em qualquer tela do painel. Se a conversa tem atendente online, toca nele primeiro e nos demais depois de alguns segundos.', 'When someone calls, it rings for everyone with WhatsApp access, on any panel screen. If the conversation has an agent online, it rings them first and the others a few seconds later.'),
            t('Clique em Atender e permita o microfone. Quem atende primeiro leva a chamada, e a conversa vai para Minhas com o bot desligado.', 'Click Answer and allow the microphone. Whoever answers first gets the call, and the conversation moves to Mine with the bot off.'),
            t('Durante a chamada, use Mudo e Encerrar no cartão no canto da tela. Você pode navegar pelo painel sem derrubar a ligação.', 'During the call, use Mute and Hang up on the card in the corner of the screen. You can move around the panel without dropping the call.'),
            t('Para ligar, clique em Ligar na conversa do WhatsApp ou em Leads. Se o contato ainda não permitiu ligações, peça a permissão ali mesmo: ele responde no WhatsApp e a resposta aparece na conversa.', 'To call, click Call in the WhatsApp conversation or in Leads. If the contact hasn’t allowed calls yet, ask right there: they answer in WhatsApp and the reply shows up in the chat.'),
            t('Cada chamada fica na conversa e em Leads (ícone de telefone), com status, duração e quem atendeu.', 'Each call stays in the conversation and in Leads (phone icon), with status, duration and who answered.'),
          ],
          rules: [
            t('A Meta só ativa ligações em contas com limite de 2.000 destinatários por dia ou mais.', 'Meta only enables calling on accounts with a limit of 2,000 recipients per day or more.'),
            t('Só dá para ligar para contatos com opt-in de WhatsApp e que permitiram ligações. A permissão vale 7 dias ou para sempre, como o cliente escolher, e ele pode tirá-la quando quiser.', 'You can only call contacts with WhatsApp opt-in who allowed calls. Permission lasts 7 days or forever, as the customer chooses, and they can revoke it anytime.'),
            t('O pedido de permissão só sai com a conversa aberta nas últimas 24h, no máximo 1 por dia e 2 por semana por contato. 4 ligações seguidas sem resposta fazem a Meta cancelar a permissão.', 'The permission request only goes out with the conversation open in the last 24h, at most 1 per day and 2 per week per contact. 4 unanswered calls in a row make Meta revoke the permission.'),
            t('Recusar encerra a chamada para todos, não só para você.', 'Declining ends the call for everyone, not just for you.'),
            t('Recarregar ou fechar a aba durante a chamada encerra a ligação.', 'Reloading or closing the tab during a call ends it.'),
            t('Muitas chamadas sem resposta fazem a Meta esconder o botão de ligar. Use o horário de atendimento para evitar isso.', 'Too many unanswered calls make Meta hide the call button. Use call hours to avoid this.'),
            t('Se a chamada conectar sem áudio, sua rede pode estar bloqueando a conexão: teste outra rede.', 'If the call connects without audio, your network may be blocking it: try another network.'),
          ],
        } satisfies Section] : []),
        {
          id: 'templates',
          icon: FileText,
          title: 'Templates',
          route: '/app/templates',
          routeLabel: t('Abrir Templates', 'Open Templates'),
          intro: t(
            'Mensagens pré-aprovadas pela Meta, usadas para iniciar conversas, enviar campanhas e falar fora da janela de 24h.',
            'Messages pre-approved by Meta, used to start conversations, send campaigns and talk outside the 24h window.',
          ),
          steps: [
            t('Clique em Novo Template, dê um nome em minúsculas com sublinhado (ex.: boas_vindas) e escolha idioma e categoria.', 'Click New Template, give it a lowercase name with underscores (e.g. welcome_offer) and choose language and category.'),
            t('Escreva o corpo. Use + variável para inserir {{1}}, {{2}}…, preenchidos no envio.', 'Write the body. Use + variable to insert {{1}}, {{2}}…, filled in when sending.'),
            t('Envie para aprovação. O status fica PENDING até a Meta aprovar (APPROVED) ou recusar (REJECTED).', 'Submit for approval. The status stays PENDING until Meta approves (APPROVED) or rejects (REJECTED).'),
            t('Clique em Sincronizar para atualizar os status e trazer templates criados direto na Meta.', 'Click Sync to update statuses and bring in templates created directly at Meta.'),
          ],
          rules: [
            t('Categorias: Marketing (ofertas, novidades), Utilidade (pedido, agendamento) e Autenticação (códigos).', 'Categories: Marketing (offers, news), Utility (orders, appointments) and Authentication (codes).'),
            t('A Meta cobra cada envio conforme a categoria. Os valores na tela são estimativas.', 'Meta bills each message according to its category. The amounts on screen are estimates.'),
          ],
          links: [
            { label: t('Templates de mensagem (Meta)', 'Message templates (Meta)'), url: 'https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates' },
            { label: t('Preços do WhatsApp Business', 'WhatsApp Business pricing'), url: 'https://developers.facebook.com/docs/whatsapp/pricing' },
          ],
        },
        {
          id: 'consentimento',
          icon: UserCheck,
          title: t('Consentimento (opt-in e opt-out)', 'Consent (opt-in and opt-out)'),
          route: '/app/leads',
          routeLabel: t('Abrir Leads', 'Open Leads'),
          intro: t(
            'A Meta exige que mensagens iniciadas pela empresa (templates, disparos e follow-ups) só vão para quem aceitou recebê-las. O sistema registra esse consentimento e avisa antes de enviar para quem não tem.',
            'Meta requires business-initiated messages (templates, broadcasts and follow-ups) to go only to people who agreed to receive them. The system records that consent and warns you before sending to anyone without it.',
          ),
          steps: [
            t('Em Leads, clique em "Sem opt-in" para registrar o consentimento. A data e a origem ficam salvas.', 'In Leads, click "No opt-in" to record consent. The date and source are saved.'),
            t('Na importação por planilha, inclua a coluna opt_in com sim ou não.', 'When importing a spreadsheet, include an opt_in column with yes or no.'),
            t('Ao enviar um template no chat, marque a confirmação de opt-in.', 'When sending a template in the chat, tick the opt-in confirmation.'),
            t('Se o cliente enviar SAIR, PARAR ou STOP, o opt-out é automático e ele recebe uma confirmação. VOLTAR ou START reativa.', 'If the customer sends STOP (or SAIR/PARAR), opt-out is automatic and they get a confirmation. START (or VOLTAR) reactivates.'),
          ],
          rules: [
            t('Para contatos sem opt-in, o sistema avisa os riscos (bloqueios, queda de qualidade, número restrito ou banido pela Meta, responsabilidade pela LGPD) e só envia se você marcar que entende os riscos. O envio fica marcado na mensagem.', 'For contacts without opt-in, the system shows the risks (blocks, lower quality, the number restricted or banned by Meta, data protection liability) and only sends if you tick that you understand them. The message is flagged.'),
            t('Quem pediu para sair (opt-out) nunca recebe, nem aceitando o risco.', 'Contacts who opted out never receive messages, even if you accept the risk.'),
          ],
          links: [{ label: t('Como obter opt-in (Meta)', 'Getting opt-in (Meta)'), url: 'https://developers.facebook.com/docs/whatsapp/overview/getting-opt-in' }],
        },
        {
          id: 'disparos',
          icon: Send,
          title: t('Disparos', 'Broadcasts'),
          route: '/app/followups',
          routeLabel: t('Abrir Disparos', 'Open Broadcasts'),
          intro: t(
            'Envie um template aprovado para vários contatos de uma vez: campanhas, avisos e reativação de clientes.',
            'Send an approved template to many contacts at once: campaigns, announcements and customer win-back.',
          ),
          steps: [
            t('Em Follow-ups → Disparar, importe uma planilha (Excel, LibreOffice ou CSV) com nome, telefone, opt_in e as colunas que quiser, como cidade ou nome_da_loja, ou use os leads que já existem.', 'In Follow-ups → Send, import a spreadsheet (Excel, LibreOffice or CSV) with name, phone, opt_in and any extra columns, such as city or store name, or use your existing leads.'),
            t('Selecione os contatos, ou todos, e clique em Disparar.', 'Select contacts, or all of them, and click Send.'),
            t('Escolha o template e preencha as variáveis. Para personalizar por contato, toque num campo: {{primeiro_nome}}, {{cidade}}… Com padrão para quem não tem o dado: {{primeiro_nome|tudo bem}}. Em Templates → Disparar, o envio vai para toda a base com opt-in.', 'Pick the template and fill in the variables. To personalize per contact, tap a field: {{primeiro_nome}}, {{cidade}}… With a default for contacts missing the data: {{primeiro_nome|tudo bem}}. In Templates → Broadcast, it goes to your whole opted-in base.'),
            t('O disparo roda em segundo plano: acompanhe o progresso e use Parar disparo se precisar.', 'The broadcast runs in the background: follow the progress and use Stop broadcast if needed.'),
            t('Acompanhe em Aguardando (sem resposta) e Responderam.', 'Track it in Awaiting reply and Replied.'),
          ],
          rules: [
            t('Só contatos com opt-in aparecem na lista, e quem fez opt-out nunca recebe.', 'Only opted-in contacts appear in the list, and anyone who opted out never receives it.'),
            t('A planilha pode ser .xlsx, .xlsm, .xls, .ods, .xml ou .csv, com até 10 MB e 50.000 linhas. O cabeçalho pode ficar abaixo de linhas de título, e vale a primeira aba que tiver uma coluna de telefone (telefone, celular ou whatsapp). Só os valores são lidos: macros não são executadas.', 'The spreadsheet can be .xlsx, .xlsm, .xls, .ods, .xml or .csv, up to 10 MB and 50,000 rows. The header can sit below title rows, and the first sheet with a phone column (telefone, celular or whatsapp) is used. Only values are read: macros are never run.'),
            t('Telefones da planilha são padronizados para 55DDDNÚMERO. Duplicados e inválidos são ignorados.', 'Spreadsheet phones are normalized to country code + area code + number. Duplicates and invalid ones are skipped.'),
            t('Contato sem o campo usado na variável (e sem padrão) é pulado, para a mensagem nunca sair com {{campo}} vazio.', 'A contact missing a field used in a variable (with no default) is skipped, so the message never goes out with an empty {{field}}.'),
          ],
        },
        {
          id: 'follow-up',
          icon: Repeat,
          title: t('Follow-up automático', 'Automatic follow-up'),
          route: '/app/followups',
          routeLabel: t('Abrir Follow-ups → Automático', 'Open Follow-ups → Automatic'),
          intro: t(
            'Se o cliente não responder a um template em alguns dias, o sistema envia outro template aprovado, sozinho, no horário que você escolher.',
            "If the customer doesn't reply to a template within a few days, the system sends another approved template by itself, at the hours you choose.",
          ),
          steps: [
            t('Em Follow-ups → Automático → Nova regra, escolha a qual template a regra se aplica, ou qualquer um.', 'In Follow-ups → Automatic → New rule, choose which template the rule applies to, or any.'),
            t('Defina quantos dias esperar (de 1 a 13), o template de follow-up e as variáveis.', 'Set how many days to wait (1 to 13), the follow-up template and the variables.'),
            t('Defina a janela de horário (horário de Brasília) e salve. Use a chave para pausar.', 'Set the time window (Brasília time) and save. Use the switch to pause.'),
          ],
          rules: [
            t('Só no WhatsApp: no Instagram, a Meta não permite mensagens depois de 24h sem resposta.', "WhatsApp only: on Instagram, Meta doesn't allow messages after 24h without a reply."),
            t('No máximo um follow-up por envio, nunca follow-up de follow-up, só para quem tem opt-in e até 14 dias depois do envio original.', 'At most one follow-up per message, never a follow-up of a follow-up, opted-in contacts only, and up to 14 days after the original.'),
            t('Não vai follow-up para conversa em "Minhas" (um atendente assumiu) nem para lead com venda fechada ou perdido. Ao liberar a conversa, volta a valer.', 'No follow-up for conversations in "Mine" (an agent took over) or for leads with a closed sale or marked lost. Once the conversation is released, it applies again.'),
            t('Fechou a venda? Clique em "Fechou venda" na conversa ou em Leads e informe o valor: o lead vira cliente e entra no faturamento do Início.', 'Closed the sale? Click "Closed sale" in the conversation or in Leads and enter the amount: the lead becomes a customer and counts toward revenue on Home.'),
            t('O sistema verifica as regras a cada 10 minutos.', 'The system checks the rules every 10 minutes.'),
          ],
        },
        {
          id: 'ia',
          icon: Bot,
          title: t('Assistente de IA', 'AI assistant'),
          route: '/app/ia',
          routeLabel: t('Abrir IA & Conhecimento', 'Open AI & Knowledge'),
          intro: t(
            'Um assistente (Gemini) responde no WhatsApp com base nos documentos da sua empresa. Se ficar indisponível ou o cliente pedir uma pessoa, a conversa vai para a fila Espera.',
            'An assistant (Gemini) replies on WhatsApp based on your company documents. If it is unavailable or the customer asks for a person, the conversation goes to the Waiting queue.',
          ),
          steps: [
            t('Em "Qual IA usar", deixe a IA do Prospecta (já incluída no plano) ou escolha usar a sua própria chave da Gemini, criada no Google AI Studio.', 'In "Which AI to use", keep the Prospecta AI (included in your plan) or choose your own Gemini key, created in Google AI Studio.'),
            t('Escreva as instruções: tom de voz, o que pode e o que não pode dizer.', 'Write the instructions: tone of voice, what it can and cannot say.'),
            t('Envie PDFs para a base de conhecimento: catálogo, perguntas frequentes, políticas e preços.', 'Upload PDFs to the knowledge base: catalog, FAQ, policies and prices.'),
            t('Em "Quando a IA deve te chamar", diga o que conta como interesse (ex.: pediu a tabela, quer agendar). Em branco vale o padrão.', 'In "When the AI should call you", say what counts as interest (e.g. asked for the price list, wants to book). Blank uses the default.'),
            t('Ligue "IA ativa". Ela responde nas conversas com Bot ON quando nenhuma palavra-chave respondeu.', 'Turn on "AI enabled". It replies in conversations with Bot ON when no keyword replied.'),
          ],
          rules: [
            t('Regras fixas: responde só sobre o seu negócio, diz que é automatizada quando perguntada e nunca pede senhas ou dados de cartão.', 'Fixed rules: it only answers about your business, says it is automated when asked and never asks for passwords or card details.'),
            t('Lead interessado: a IA avisa o cliente que um atendente vai continuar, desliga o bot da conversa, marca o lead como Qualificado e você recebe um alerta 🔥 no painel e no celular.', 'Interested lead: the AI tells the customer an agent will continue, turns off the conversation bot, marks the lead as Qualified and you get a 🔥 alert on the panel and on your phone.'),
            t('Com a IA do Prospecta, o plano inclui um número de atendimentos por mês, somando a agência e as empresas-filhas. "Comprar mais" gera um Pix de um pacote extra, que não vence. Quando acaba, as conversas vão para a fila humana.', 'With the Prospecta AI, your plan includes a number of conversations per month, shared by the agency and its client businesses. "Buy more" creates a Pix for an extra pack that does not expire. When it runs out, conversations go to the human queue.'),
            t('Em horário de pico, a resposta pode esperar alguns segundos na fila antes de sair. Se a espera passar do limite, a conversa vai para a fila humana.', 'At peak times, a reply may wait a few seconds in the queue before it goes out. If the wait goes over the limit, the conversation goes to the human queue.'),
            t('Com a sua própria chave, não há limite do plano: o Google cobra direto de você.', 'With your own key, there is no plan limit: Google bills you directly.'),
          ],
          links: [{ label: 'Google AI Studio: API key', url: 'https://aistudio.google.com/app/apikey' }],
        },
      ],
    },
    {
      title: 'Instagram',
      sections: [
        {
          id: 'instagram-publicar',
          icon: Camera,
          title: t('Publicar e agendar', 'Publish and schedule'),
          route: '/app/publicar',
          routeLabel: t('Abrir Publicar & Automação', 'Open Publish & Automation'),
          intro: t(
            'Publique fotos, vídeos/Reels e stories na conta conectada, na hora ou agendado, e veja as métricas da conta e de cada mídia.',
            'Publish photos, videos/Reels and stories to the connected account, right away or scheduled, and see account and media insights.',
          ),
          steps: [
            t('Escolha onde publicar (Feed ou Story) e o tipo (Imagem ou Vídeo), e envie o arquivo ou cole uma URL pública.', 'Choose where to publish (Feed or Story) and the type (Image or Video), then upload the file or paste a public URL.'),
            t('No feed, escreva a legenda e as hashtags. Story não tem legenda.', 'On the feed, write the caption and hashtags. Stories have no caption.'),
            t('Clique em Publicar Agora, ou escolha data e hora e clique em Agendar.', 'Click Publish Now, or choose date and time and click Schedule.'),
            t('Acompanhe em Agendados e veja os resultados em Mídias & Métricas.', 'Track it in Scheduled and see results in Media & Insights.'),
            t('Em Mídias & Métricas, "Gerenciar comentários" abre os comentários do post: comente, responda, oculte, reexiba ou exclua.', 'In Media & Insights, "Manage comments" opens the post comments: comment, reply, hide, unhide or delete.'),
          ],
          rules: [
            t('Formatos: JPEG, PNG ou WebP até 8 MB (PNG e WebP viram JPEG, que é o que a Meta aceita); MP4 ou MOV até 50 MB.', 'Formats: JPEG, PNG or WebP up to 8 MB (PNG and WebP become JPEG, which is what Meta accepts); MP4 or MOV up to 50 MB.'),
            t('Story: vertical (9:16), vídeo de até 60 segundos. A Meta não deixa pôr figurinha, link, enquete, música nem texto pela API, então a arte vai pronta. Não tem automação de comentário.', 'Story: vertical (9:16), video up to 60 seconds. Meta does not allow stickers, links, polls, music or text through the API, so the artwork must be ready. No comment automation.'),
            t('Agendamento até 15 dias à frente.', 'Scheduling up to 15 days ahead.'),
            t('O plano limita os posts agendados por vez, o espaço de mídia guardada e as automações ativas; o uso aparece no topo da tela.', 'The plan limits scheduled posts at a time, stored media space and active automations; usage shows at the top of the screen.'),
            t('A mídia é apagada assim que o post sai no Instagram. Upload que não vira post some em 24 horas, e post que falhou perde a mídia depois de 7 dias.', 'Media is deleted as soon as the post goes out on Instagram. Uploads that never become a post are removed after 24 hours, and failed posts lose their media after 7 days.'),
            t('A automação de comentário de um post desliga sozinha depois de 30 dias sem alteração. Dá para religar em Automações.', 'A post comment automation turns itself off after 30 days without changes. You can turn it back on in Automations.'),
          ],
          links: [
            { label: t('Publicação de conteúdo (Meta)', 'Content publishing (Meta)'), url: 'https://developers.facebook.com/docs/instagram-platform/content-publishing' },
            { label: t('Moderação de comentários (Meta)', 'Comment moderation (Meta)'), url: 'https://developers.facebook.com/docs/instagram-platform/comment-moderation' },
          ],
        },
        {
          id: 'automacao-comentario',
          icon: Zap,
          title: t('Comentário vira Direct', 'Comment to Direct'),
          route: '/app/publicar',
          routeLabel: t('Abrir Publicar & Automação', 'Open Publish & Automation'),
          intro: t(
            'Quem comentar a palavra-chave no post recebe uma resposta pública e uma mensagem privada no Direct. Se responder, recebe a segunda mensagem, com o link, e a conversa passa para a equipe.',
            'Anyone who comments the keyword on the post gets a public reply and a private Direct message. If they reply, they get the second message, with the link, and the chat goes to the team.',
          ),
          steps: [
            t('Ao publicar ou agendar, ligue "Automação de comentário neste post".', 'When publishing or scheduling, turn on "Comment automation on this post".'),
            t('Defina a palavra-chave (ex.: QUERO), a resposta pública e a 1ª mensagem do Direct.', 'Set the keyword (e.g. WANT), the public reply and the 1st Direct message.'),
            t('Se quiser, escreva a 2ª mensagem com o link, enviada quando a pessoa responder.', 'If you want, write the 2nd message with the link, sent when the person replies.'),
            t('Acompanhe, pause ou remova em "Automações cadastradas".', 'Track, pause or remove it in "Your automations".'),
          ],
          rules: [
            t('Variáveis: {{primeiro_nome}}, {{nome}} e {{usuario}}.', 'Variables: {{primeiro_nome}} (first name), {{nome}} (name) and {{usuario}} (username).'),
            t('A Meta permite uma resposta privada por comentário, em até 7 dias.', 'Meta allows one private reply per comment, within 7 days.'),
            t('Quem comenta vira lead automaticamente, com a origem "Comentário".', 'Commenters automatically become leads, with source "Comment".'),
          ],
          links: [{ label: t('Respostas privadas (Meta)', 'Private replies (Meta)'), url: 'https://developers.facebook.com/docs/instagram-platform/private-replies' }],
        },
        {
          id: 'instagram-direct',
          icon: Inbox,
          title: 'Direct',
          route: '/app/instagram-dm',
          routeLabel: t('Abrir Direct', 'Open Direct'),
          intro: t(
            'As mensagens do Instagram Direct da conta conectada, com filas Espera e Minhas, mídia recebida e reações do cliente.',
            'Instagram Direct messages of the connected account, with Waiting and Mine queues, received media and customer reactions.',
          ),
          rules: [
            t('O Instagram só permite responder até 24h depois da última mensagem do cliente. Depois disso, a caixa de texto fica bloqueada.', "Instagram only allows replies within 24h of the customer's last message. After that, the text box is locked."),
            t('Por enquanto, o envio pelo sistema é só de texto.', 'For now, sending from the system is text only.'),
          ],
        },
      ],
    },
    {
      title: t('Leads e anúncios', 'Leads and ads'),
      sections: [
        {
          id: 'leads',
          icon: Users,
          title: 'Leads',
          route: '/app/leads',
          routeLabel: t('Abrir Leads', 'Open Leads'),
          intro: t(
            'Todos os contatos captados por WhatsApp, Instagram (comentário e Direct) e formulários de anúncios, com origem, anúncio, score e status.',
            'All contacts captured from WhatsApp, Instagram (comments and Direct) and ad forms, with source, ad, score and status.',
          ),
          steps: [
            t('Clique em Novo lead para cadastrar um contato. Com telefone, as mensagens desse número no WhatsApp caem no mesmo lead.', 'Click New lead to add a contact. With a phone, WhatsApp messages from that number land on the same lead.'),
            t('Use a busca e os filtros por status e por score (Quentes, Mornos e Frios).', 'Use search and the status and score filters (Hot, Warm and Cold).'),
            t('Clique em Analisar Leads para calcular o score.', 'Click Score Leads to calculate the score.'),
            t('Clique no status para mudar o estágio: Novo, Contactado, Qualificado, Convertido ou Perdido.', 'Click the status to change the stage: New, Contacted, Qualified, Converted or Lost.'),
            t('Use Mesclar quando a mesma pessoa aparece em dois canais, como Instagram e WhatsApp.', 'Use Merge when the same person appears on two channels, such as Instagram and WhatsApp.'),
            t('Exportar CSV baixa uma planilha (abre no Excel e no Google Sheets): Interessados (quentes, qualificados e convertidos) ou a lista com os filtros atuais.', 'Export CSV downloads a spreadsheet (opens in Excel and Google Sheets): Interested (hot, qualified and converted) or the list with the current filters.'),
          ],
          tips: [t('O selo "Anúncio" indica que o lead veio de um anúncio (Click-to-WhatsApp, Direct ou formulário).', 'The "Ad" badge means the lead came from an ad (Click-to-WhatsApp, Direct or form).')],
        },
        {
          id: 'campanhas',
          icon: Megaphone,
          title: t('Campanhas', 'Campaigns'),
          route: '/app/marketing',
          routeLabel: t('Abrir Campanhas', 'Open Campaigns'),
          intro: t(
            'Veja o que está dando resultado e o que precisa de atenção, crie campanhas completas em 4 passos e descubra quanto cada anúncio vendeu de verdade.',
            'See what is working and what needs attention, create complete campaigns in 4 steps and find out how much each ad really sold.',
          ),
          steps: [
            t('No topo, escolha a conta de anúncios e o período (7, 14, 30 ou 90 dias). Os números vêm comparados com o período anterior: seta verde é melhora, vermelha é piora.', 'At the top, pick the ad account and the period (7, 14, 30 or 90 days). Numbers are compared with the previous period: a green arrow is better, red is worse.'),
            t('Avisos em vermelho mostram anúncios reprovados, em análise ou sem forma de pagamento. Clique no selo para ver o motivo que a Meta informou.', 'Red notices show rejected ads, ads in review or with no payment method. Click the badge to see the reason Meta gave.'),
            t('"O que o sistema notou" aponta gasto sem resultado, custo subindo, público cansado e a campanha com melhor custo. Cada aviso traz uma sugestão.', '"What the system noticed" points out spend with no results, rising costs, audience fatigue and the cheapest campaign. Each notice comes with a suggestion.'),
            t('O "?" ao lado de cada métrica explica o que ela significa e quando é bom ou ruim.', 'The "?" next to each metric explains what it means and when it is good or bad.'),
            t('Nova Campanha abre um assistente: objetivo (conversas no WhatsApp, visitas ao site ou alcance), público e orçamento, o anúncio e a revisão. No fim, crie pausada ou já publique.', 'New Campaign opens a wizard: goal (WhatsApp conversations, website visits or reach), audience and budget, the ad and a review. At the end, create it paused or publish right away.'),
            t('"Do anúncio à venda" cruza o gasto de cada anúncio com os leads que ele trouxe e as vendas registradas com "Fechou venda": custo por lead, faturamento e retorno real.', '"From ad to sale" crosses the spend of each ad with the leads it brought and the sales recorded with "Closed sale": cost per lead, revenue and real return.'),
            t('Na campanha, veja o gráfico por dia, o desempenho por idade, gênero, plataforma e região, e cada conjunto e anúncio com seus números. Pause, duplique, exclua ou mude o orçamento pelos botões.', 'Inside a campaign, see the daily chart, performance by age, gender, platform and region, and each ad set and ad with its numbers. Pause, duplicate, delete or change the budget with the buttons.'),
          ],
          rules: [
            t('Anúncios de crédito, emprego, moradia, política ou jogos exigem declarar a categoria especial.', 'Ads about credit, employment, housing, politics or gambling require declaring the special category.'),
            t('A segmentação que você escolhe é respeitada: o Público Advantage+ fica desligado.', 'The targeting you choose is respected: Advantage+ audience stays off.'),
            t('Conjunto com orçamento no nível da campanha ou orçamento total não mostra o lápis.', 'Ad sets with a campaign-level or lifetime budget do not show the pencil.'),
            t('Para conversas no WhatsApp, a Página do Facebook escolhida precisa estar ligada ao número do WhatsApp.', 'For WhatsApp conversations, the chosen Facebook Page must be linked to the WhatsApp number.'),
            t('Os avisos automáticos são sugestões a partir dos números. Confira antes de mudar algo.', 'The automatic notices are suggestions based on the numbers. Double-check before changing anything.'),
            t('O gasto é cobrado pela Meta direto na sua conta de anúncios.', 'Spend is billed by Meta directly to your ad account.'),
          ],
          links: [
            { label: t('Categorias especiais de anúncio (Meta)', 'Special ad categories (Meta)'), url: 'https://developers.facebook.com/docs/marketing-api/audiences/special-ad-category' },
            { label: t('Padrões de Publicidade da Meta', 'Meta Advertising Standards'), url: 'https://transparency.meta.com/policies/ad-standards/' },
          ],
        },
      ],
    },
    {
      title: t('Sua conta', 'Your account'),
      sections: [
        {
          id: 'equipe',
          icon: Users,
          title: t('Equipe e acessos', 'Team and access'),
          route: '/app/equipe',
          routeLabel: t('Abrir Equipe', 'Open Team'),
          intro: t(
            'Adicione pessoas à conta como Admin (acesso total) ou Agente (atende conversas) e defina quais módulos cada agente vê.',
            'Add people to the account as Admin (full access) or Agent (handles conversations) and set which modules each agent sees.',
          ),
          steps: [
            t('Novo Membro: usuário, senha, nome e função.', 'New Member: username, password, name and role.'),
            t('Para agentes, escolha os módulos (WhatsApp, Instagram, Meta Ads e IA) ou deixe "Todos".', 'For agents, choose the modules (WhatsApp, Instagram, Meta Ads and AI) or keep "All".'),
          ],
        },
        {
          id: 'agencias',
          icon: Building2,
          title: t('Agências e clientes', 'Agencies and clients'),
          route: '/app/clientes',
          routeLabel: t('Abrir Clientes', 'Open Clients'),
          intro: t(
            'Contas do tipo Agência criam um ambiente isolado para cada cliente, com login próprio, e alternam entre eles pelo seletor no topo do menu.',
            'Agency accounts create an isolated workspace for each client, with its own login, and switch between them using the selector at the top of the menu.',
          ),
          steps: [
            t('Novo Cliente: nome da empresa, e-mail do dono (recebe um link de verificação), usuário e senha.', "New Client: company name, owner's email (gets a verification link), username and password."),
            t('Acessar abre o ambiente do cliente. Para voltar, use a opção da agência no seletor.', "Open enters the client's workspace. To go back, use the agency option in the selector."),
            t('Módulos libera ou bloqueia recursos por cliente, e em Equipe → Empresas você define quem atende cada um.', 'Modules enables or blocks features per client, and in Team → Companies you define who serves each one.'),
          ],
        },
        {
          id: 'configuracoes',
          icon: Settings,
          title: t('Configurações', 'Settings'),
          route: '/app/configuracoes',
          routeLabel: t('Abrir Configurações', 'Open Settings'),
          intro: t(
            'Dados da empresa, idioma do painel e os atalhos de privacidade.',
            'Business details, panel language and privacy shortcuts.',
          ),
          steps: [
            t('Empresa: o nome da marca aparece no menu e nos e-mails do sistema. Altere e clique em Salvar.', 'Business: the brand name shows in the menu and in system emails. Change it and click Save.'),
            t('Idioma da interface: português, inglês ou espanhol. Vale só para o seu navegador e muda na hora.', 'Interface language: Portuguese, English or Spanish. It applies to your browser only and changes right away.'),
            t('Privacidade e dados: atalhos para Conexões Meta (desconectar contas), Exclusão de Dados, Política de Privacidade e Termos de Serviço.', 'Privacy and data: shortcuts to Meta Connections (disconnect accounts), Data Deletion, Privacy Policy and Terms of Service.'),
          ],
        },
        {
          id: 'planos',
          icon: CreditCard,
          title: t('Planos', 'Plans'),
          route: '/app/planos',
          routeLabel: t('Abrir Planos', 'Open Plans'),
          intro: t(
            'Mostra a situação da sua conta (teste grátis, plano pago, em atraso ou cortesia) e os planos, com preço e o que cada um inclui.',
            'Shows your account status (free trial, paid plan, overdue or courtesy) and the plans, with price and what each one includes.',
          ),
          steps: [
            t('Depois que o cadastro é aprovado, você tem alguns dias de teste grátis, sem cartão. O painel avisa quando faltam 3 dias.', 'Once your sign-up is approved, you get a few free trial days, no card. The panel warns you when 3 days are left.'),
            t('Clique em Assinar no plano, informe nome e CPF ou CNPJ e escolha a forma de pagamento. No cartão, a página segura do Asaas abre em outra aba: você digita o cartão uma vez e as mensalidades são cobradas nele sozinhas. No Pix, o QR Code aparece na tela. A tela confirma sozinha.', "Click Subscribe on a plan, enter the name and CPF or CNPJ and choose the payment method. By card, Asaas' secure page opens in a new tab: you enter the card once and monthly fees are charged to it automatically. By Pix, the QR code shows on screen. The screen confirms by itself."),
            t('A cobrança se repete todo mês. Para trocar entre cartão e Pix, use Trocar para cartão ou Trocar para Pix no quadro do plano. Para trocar de plano, clique em Mudar para este plano; para parar, em Cancelar renovação.', 'Billing repeats every month. To switch between card and Pix, use Switch to card or Switch to Pix in the plan box. To switch plans, click Switch to this plan; to stop, click Cancel renewal.'),
          ],
          rules: [
            t('Se o pagamento atrasar, o acesso continua por alguns dias de tolerância. Depois, só a tela de Planos funciona até pagar.', 'If payment is late, access continues for a few grace days. After that, only the Plans screen works until you pay.'),
            t('Se o cartão for recusado, você recebe um email e a tela de Planos mostra o botão Atualizar cartão e pagar.', 'If the card is declined, you get an email and the Plans screen shows the Update card and pay button.'),
            t('Ao cancelar, o acesso vai até o fim do período já pago.', 'If you cancel, access lasts until the end of the period you already paid.'),
            t('Os limites do plano (usuários, empresas clientes, módulos e uso da IA) valem enquanto ele estiver ativo.', 'Plan limits (users, client companies, modules and AI usage) apply while it is active.'),
            t('Subcontas de agência têm o plano que a agência pagou para elas. As antigas, sem plano próprio, usam o plano da agência.', "Agency sub-accounts have the plan the agency paid for them. Older ones, without their own plan, use the agency's plan."),
            t('A subconta não vê preços nem compra plano: ao abrir Planos, aparece só a situação do acesso e o pedido para falar com a agência.', 'A sub-account does not see prices or buy plans: opening Plans shows only the access status and a note to talk to the agency.'),
          ],
        },
        ...(superAdmin ? [{
          id: 'super-admin',
          icon: Shield,
          title: 'Super Admin',
          route: '/app/super-admin',
          routeLabel: t('Abrir Super Admin', 'Open Super Admin'),
          intro: t(
            'Só para os e-mails em SUPER_ADMIN_EMAILS. Aqui você libera quem pode entrar no sistema e escolhe os módulos de cada conta.',
            'Only for the emails in SUPER_ADMIN_EMAILS. Here you let people into the system and choose each account’s modules.',
          ),
          steps: [
            t('Aguardando: cadastros novos que ainda não entram no painel. O número aparece no menu, ao lado de Super Admin, e você recebe um e-mail a cada cadastro.', 'Waiting: new sign-ups that can’t get in yet. The count shows in the menu next to Super Admin, and you get an email for each sign-up.'),
            t('Aprovar acesso libera a conta e manda um e-mail avisando o cliente. Recusar bloqueia a entrada.', 'Approve access unlocks the account and emails the customer. Reject blocks sign-in.'),
            t('Aprovadas e Recusadas listam as demais contas. Use a busca por nome ou e-mail.', 'Approved and Rejected list the other accounts. Use the search by name or email.'),
            t('Em cada conta, marque os módulos liberados (WhatsApp, Instagram, Meta Ads e IA) e clique em Salvar módulos.', 'On each account, tick the enabled modules (WhatsApp, Instagram, Meta Ads and AI) and click Save modules.'),
            t('Embaixo de cada conta aparece a situação da cobrança. "Liberar teste sem cobrança" dá acesso grátis até uma data (ou sem prazo), com o plano que você escolher. "Dar teste grátis" começa um novo teste de alguns dias.', 'Below each account you see its billing status. "Grant free access" gives free access until a date (or with no end), on the plan you choose. "Give free trial" starts a new trial of a few days.'),
            t('Na aba Planos, mude preço, limites, módulos e itens de cada plano, ou crie um novo. O preço novo vale para as próximas assinaturas.', 'In the Plans tab, change each plan’s price, limits, modules and items, or create a new one. New prices apply to the next subscriptions.'),
          ],
          rules: [
            t('Empresas-filhas de uma agência herdam a aprovação e os bloqueios da conta-mãe.', 'An agency’s client businesses inherit the parent account’s approval and blocks.'),
            t('Os bloqueios e limites por pagamento só valem com BILLING_ENFORCED=true no servidor. Antes disso, os prazos e avisos aparecem, mas ninguém é bloqueado.', 'Payment blocks and limits only apply with BILLING_ENFORCED=true on the server. Before that, deadlines and notices show, but nobody is blocked.'),
          ],
        }] : []),
        {
          id: 'celular',
          icon: Smartphone,
          title: t('Usar no celular', 'Using it on a phone'),
          route: '/instalar',
          routeLabel: t('Instalar o app', 'Install the app'),
          intro: t(
            'O painel funciona no navegador do celular. Instalando o app (sem loja), ele ganha ícone na tela, abre direto no login e recebe notificações.',
            'The panel works in your phone browser. Installing the app (no store needed) adds an icon, opens straight on the login and receives notifications.',
          ),
          steps: [
            t('Abra /instalar e toque em Instalar app. No iPhone: Safari → Compartilhar → "Adicionar à Tela de Início".', 'Open /instalar and tap Install app. On iPhone: Safari → Share → "Add to Home Screen".'),
            t('No sino (topo do painel), toque em "Ativar notificações neste aparelho" e depois em Testar.', 'In the bell (top of the panel), tap "Turn on notifications on this device" and then Test.'),
            t('No sino, desligue "Toda mensagem nova" para silenciar todos. Para silenciar um contato, toque no sino dentro da conversa. O aviso 🔥 de lead interessado continua chegando.', 'In the bell, turn off "Every new message" to mute everyone. To mute one contact, tap the bell inside the conversation. The 🔥 interested-lead alert still comes through.'),
            t('Toque no ícone de três linhas, no topo, para abrir o menu.', 'Tap the three-line icon at the top to open the menu.'),
            t('Nas caixas de entrada, a lista e a conversa ocupam a tela inteira. Use a seta para voltar à lista.', 'In the inboxes, the list and the conversation take the whole screen. Use the arrow to go back to the list.'),
            t('Toque numa mensagem para ver Responder e Reagir. No teclado do celular, Enter quebra a linha, e a mensagem sai pelo botão de enviar.', 'Tap a message to see Reply and React. On the phone keyboard, Enter adds a new line, and the message goes out with the send button.'),
          ],
        },
        {
          id: 'privacidade',
          icon: Shield,
          title: t('Privacidade e dados', 'Privacy and data'),
          route: '/app/configuracoes',
          routeLabel: t('Abrir Configurações', 'Open Settings'),
          intro: t(
            'Os tokens da Meta ficam criptografados e isolados por empresa. Você pode desconectar integrações e pedir a exclusão dos dados a qualquer momento.',
            'Meta tokens are encrypted and isolated per business. You can disconnect integrations and request data deletion at any time.',
          ),
          links: [
            { label: t('Política de Privacidade', 'Privacy Policy'), url: '/privacy' },
            { label: t('Termos de Serviço', 'Terms of Service'), url: '/terms' },
            { label: t('Exclusão de Dados', 'Data Deletion'), url: '/data-deletion' },
          ],
        },
        {
          id: 'problemas',
          icon: LifeBuoy,
          title: t('Problemas comuns', 'Troubleshooting'),
          intro: t('Mensagens que você pode ver e o que fazer.', 'Messages you may see and what to do.'),
          rules: [
            t('"Janela de 24h expirada": o cliente não escreve há mais de 24h. Envie um template, com opt-in.', '"24-hour window expired": the customer hasn\'t written in over 24h. Send a template, with opt-in.'),
            t('"Contato sem opt-in": registre o consentimento em Leads ou marque a confirmação ao enviar o template.', '"No opt-in on record": record consent in Leads or tick the confirmation when sending the template.'),
            t('"Contato pediu opt-out": a pessoa enviou SAIR ou STOP. Ela só volta a receber se mandar VOLTAR ou START.', '"Contact opted out": the person sent STOP. They only receive messages again if they send START.'),
            t('Template recusado: revise o texto (sem conteúdo proibido, variáveis com contexto) e envie de novo.', 'Template rejected: review the text (no prohibited content, variables with context) and submit again.'),
            t('Mensagens não chegam: confira em Conexões Meta se o status é "Conectado". Se expirou, reconecte.', 'Messages not arriving: check in Meta Connections that the status is "Connected". If it expired, reconnect.'),
            t('"O número não está registrado na Cloud API" (erro 133010): em Conexões Meta → WhatsApp, clique em Registrar número.', '"The number is not registered on the Cloud API" (error 133010): in Meta Connections → WhatsApp, click Register number.'),
            t('"Destinatário não está na lista de números de teste": com o app em desenvolvimento, só números adicionados no painel da Meta recebem mensagens.', '"Recipient is not in the test number list": while the app is in development, only numbers added in the Meta dashboard receive messages.'),
            ...(callingOn ? [
              t('"O microfone está bloqueado": libere o microfone nas permissões do navegador, no ícone ao lado do endereço do site, e clique em Atender de novo.', '"The microphone is blocked": allow the microphone in your browser permissions, in the icon next to the site address, and click Answer again.'),
            ] : []),
          ],
        },
      ],
    },
  ]
}

function ExternalOrInternal({ url, children }: { url: string; children: ReactNode }) {
  const cls = 'inline-flex items-center gap-1.5 text-sm text-violet-300 hover:text-violet-200 underline-offset-2 hover:underline'
  if (url.startsWith('/')) return <Link to={url} className={cls}>{children}</Link>
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" className={cls}>
      {children} <ExternalLink size={12} />
    </a>
  )
}

function Contents({ list }: { list: Group[] }) {
  return (
    <div className="space-y-4">
      {list.map((group) => (
        <div key={group.title}>
          <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-4 mb-1 px-2">{group.title}</p>
          {group.sections.map((s) => (
            <a key={s.id} href={`#${s.id}`} className="block px-2 py-1.5 rounded-lg text-[13px] text-ink-3 hover:text-white hover:bg-white/[0.04]">
              {s.title}
            </a>
          ))}
        </div>
      ))}
    </div>
  )
}

export function GuideContent() {
  const { t } = useI18n()
  const { enabled: callingOn } = useCalls()
  const me = useMe()
  const location = useLocation()
  const list = groups(t, callingOn, !!me?.is_super_admin)

  useEffect(() => {
    const id = location.hash.replace('#', '')
    if (!id) return
    const el = document.getElementById(id)
    if (el) setTimeout(() => el.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50)
  }, [location.hash])

  return (
    <div className="lg:grid lg:grid-cols-[220px_1fr] lg:gap-10">
      <nav className="hidden lg:block">
        <div className="sticky top-6">
          <Contents list={list} />
        </div>
      </nav>

      <div className="min-w-0">
        <h1 className="text-2xl sm:text-3xl font-bold text-ink">{t('Guia do sistema', 'System guide')}</h1>
        <p className="text-ink-3 text-sm mt-2 max-w-2xl">
          {t(
            `Como usar cada parte do ${BRANDING.name}: onde fica, o passo a passo, as regras da Meta e onde saber mais.`,
            `How to use each part of ${BRANDING.name}: where it is, step by step, Meta's rules and where to learn more.`,
          )}
        </p>

        <details className="lg:hidden mt-5 bg-card border border-white/[0.06] rounded-xl p-3">
          <summary className="text-sm font-medium text-ink cursor-pointer">{t('Conteúdo', 'Contents')}</summary>
          <div className="mt-3">
            <Contents list={list} />
          </div>
        </details>

        {list.map((group) => (
          <div key={group.title} className="mt-8">
            <h2 className="text-[11px] font-semibold uppercase tracking-wider text-ink-3 mb-3">{group.title}</h2>
            <div className="space-y-6">
              {group.sections.map((s) => {
                const Icon = s.icon
                return (
                  <section key={s.id} id={s.id} className="scroll-mt-20 lg:scroll-mt-6 bg-card border border-white/[0.06] rounded-2xl p-5 sm:p-6">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <h3 className="flex items-center gap-2.5 text-lg font-semibold text-white">
                        <span className="w-9 h-9 shrink-0 rounded-xl bg-gradient-to-br from-violet-600 via-fuchsia-500 to-orange-400 flex items-center justify-center">
                          <Icon size={17} className="text-white" />
                        </span>
                        {s.title}
                      </h3>
                      {s.route && (
                        <Link to={s.route} className="inline-flex items-center gap-1.5 text-xs font-semibold px-3 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-500 text-white">
                          {s.routeLabel} <ArrowRight size={13} />
                        </Link>
                      )}
                    </div>
                    <p className="mt-3 text-sm text-ink-2 leading-relaxed">{s.intro}</p>

                    {s.steps && (
                      <div className="mt-4">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-3 mb-2">{t('Passo a passo', 'Step by step')}</p>
                        <ol className="space-y-2">
                          {s.steps.map((step, i) => (
                            <li key={i} className="flex gap-3 text-sm text-ink">
                              <span className="w-5 h-5 rounded-full bg-violet-500/20 text-violet-200 text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5">{i + 1}</span>
                              <span className="leading-relaxed">{step}</span>
                            </li>
                          ))}
                        </ol>
                      </div>
                    )}

                    {s.rules && (
                      <div className="mt-4 rounded-xl bg-amber-500/[0.06] border border-amber-500/20 p-4">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-amber-300/90 mb-2">
                          {s.id === 'problemas' ? t('Mensagens e soluções', 'Messages and fixes') : t('Regras e limites', 'Rules and limits')}
                        </p>
                        <ul className="space-y-1.5 list-disc list-inside text-sm text-ink">
                          {s.rules.map((r, i) => <li key={i} className="leading-relaxed">{r}</li>)}
                        </ul>
                      </div>
                    )}

                    {s.tips && (
                      <ul className="mt-4 space-y-1 text-sm text-ink-3">
                        {s.tips.map((tip, i) => <li key={i}>💡 {tip}</li>)}
                      </ul>
                    )}

                    {s.links && (
                      <div className="mt-4 flex flex-col gap-1.5">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-3">{t('Saiba mais', 'Learn more')}</p>
                        {s.links.map((l) => <ExternalOrInternal key={l.url} url={l.url}>{l.label}</ExternalOrInternal>)}
                      </div>
                    )}
                  </section>
                )
              })}
            </div>
          </div>
        ))}

        <p className="mt-8 text-xs text-ink-4">
          {t('Não encontrou o que procurava? Escreva para', "Didn't find what you were looking for? Write to")}{' '}
          <a href={`mailto:${BRANDING.supportEmail}`} className="text-violet-300 hover:text-violet-200">{BRANDING.supportEmail}</a>
        </p>
      </div>
    </div>
  )
}

/** Dentro do painel (com menu lateral). */
export default function Guide() {
  return <GuideContent />
}

/** Versão pública em /guia (sem login). */
export function PublicGuide() {
  const { t } = useI18n()
  return (
    <div className="min-h-screen bg-canvas text-ink">
      <header className="border-b border-white/[0.06]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2">
            <BrandMark className="w-7 h-7 rounded-lg" />
            <span className="text-sm font-semibold text-white">{BRANDING.name}</span>
          </Link>
          <div className="flex items-center gap-3">
            <LanguageToggle compact />
            <Link to="/login" className="text-sm font-semibold text-violet-300 hover:text-violet-200">{t('Entrar', 'Sign in')}</Link>
          </div>
        </div>
      </header>
      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-10">
        <GuideContent />
      </main>
      <footer className="border-t border-white/[0.06]">
        <LegalEntity className="max-w-6xl mx-auto px-4 sm:px-6 py-6 text-xs text-ink-4" />
      </footer>
    </div>
  )
}
