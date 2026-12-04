# Prospecta — guia do repositório

SaaS multi-tenant de atendimento e prospecção no WhatsApp, Instagram e Meta Ads.
Backend FastAPI, frontend React. Produção no Render.

---

## Stack real

### Backend (`backend/`)

| Área | O que é usado |
|---|---|
| API | Python 3.11, FastAPI, REST + WebSocket (`routes/ws.py`, `core/ws_manager.py`) |
| Banco | PostgreSQL (asyncpg) em produção, SQLite in-memory nos testes; SQLAlchemy 2.0 async |
| Auth | JWT (python-jose), bcrypt, OAuth2 da Meta |
| Segurança | Fernet para tokens em repouso (`services/meta_token_service.py`), HMAC no webhook (`_verify_signature`) |
| Fila/cache | Redis quando `REDIS_URL` existe; senão memória (`core/redis.py`, `get_store()`) |
| Testes | pytest + pytest-asyncio (`asyncio_mode = auto`), SQLite in-memory |
| Integrações | Meta Cloud API (WhatsApp, Instagram, Ads), Asaas (cobrança), Google Gemini (IA e embeddings) |

### Frontend (`frontend/`)

React 19 + TypeScript + Vite + Tailwind. Sem biblioteca de estado: `useState` e contextos
(`components/MeContext.tsx`). Ícones: lucide-react. Idiomas em `src/i18n/` — `t(pt, en)` no
código e o espanhol vem de `src/i18n/es.ts`, indexado pelo texto em português.

---

## WhatsApp: é Cloud API oficial, não Evolution/Baileys

Não existe Evolution API, Baileys nem QR Code do WhatsApp Web neste projeto. O número é
conectado pelo **Embedded Signup** da Meta (`routes/whatsapp.py`, popup do Facebook JS SDK
em `pages/ConexaoMeta.tsx`), e valem as regras da Cloud API:

- **Janela de 24 h:** mensagem livre só até 24 h depois da última mensagem do cliente
  (`services/messaging_policy.py`). Fora dela, só template aprovado.
- **Templates** são criados e aprovados na Meta, e têm categoria (marketing, utility,
  authentication, service) que define o preço — `services/wpp_pricing.py` é a fonte única.
- **Limites de envio** são do portfólio, não do número: 250 contatos/dia até a empresa ser
  verificada ou entregar 2.000 mensagens de qualidade em 30 dias (ver `messaging-limits` da Meta).
- **Opt-in/opt-out** são respeitados em `services/messaging_policy.py`.

### Dois modos de conexão

1. **Número novo, só na API:** sai do app do celular. Permite ligações pela Calling API.
2. **Coexistência** (`services/coexistence.py`): o número continua no app WhatsApp Business do
   celular e espelha tudo no Prospecta. Pula o `/register`, importa contatos e até 6 meses de
   histórico (só nas 24 h seguintes à conexão, uma vez), recebe `smb_message_echoes` do que é
   enviado pelo celular e não suporta ligações pela API.

---

## Convenções

1. **Leia o código antes de mudar.** As mesmas bibliotecas, nomes e estrutura já existentes.
2. **Comentário só onde o "porquê" não é óbvio** — e em português, como o resto do código.
3. **Texto de interface sempre nos 3 idiomas:** `t(pt, en)` no componente e a entrada
   correspondente em `src/i18n/es.ts`.
4. **Toda mudança passa por** `pytest`, `tsc -b` e `vite build` antes de ser entregue.
5. **Segredo nunca entra no repositório.** As chaves ficam no Render.

### Dependências (Python)

`backend/requirements.txt` é uma **lista travada**: versão exata de todo pacote, inclusive os que os
outros trazem junto. O Render, o Docker e o CI instalam dela. **Não edite à mão** e não troque por
faixas de versão: com faixas, cada deploy instala o que há de mais novo naquele minuto, e em 04/12/2026
o `opentelemetry-api 1.46.0` quebrou o FastAPI (toda requisição dava erro 500 e o deploy estourou o tempo).

- Para adicionar ou subir um pacote: edite `backend/requirements.in` (faixas) e gere a lista de novo:
  `uv pip compile requirements.in --universal --python-version 3.11 --no-header -o requirements.txt`
  (use `--exclude-newer <data>` para ignorar lançamentos recentes).
- Rode a bateria **no Python 3.11** (é o do Render) antes de enviar, não só no Python do seu computador.
- Para ver o que um deploy fez, olhe o resultado dele no GitHub (`/deployments`); `/health` ok não prova nada.

### Schema do banco

Não use Alembic para mudanças novas: as migrações em `backend/alembic/` estão paradas.
O schema de produção vem de `Base.metadata.create_all()` mais a lista `_MIGRATIONS` em
`app/main.py`, executados numa transação no start. **`create_all` não altera tabela que já
existe** — coluna nova em tabela existente precisa de um `ALTER TABLE ... ADD COLUMN IF NOT
EXISTS` em `_MIGRATIONS`. Os comandos têm que ser idempotentes: eles rodam a cada deploy.

---

## Processos em segundo plano

Rodam dentro do processo da API (`lifespan` em `app/main.py`): agendador de posts e
follow-ups (`services/scheduler.py`), fila de disparos (`services/broadcast_worker.py`) e
sincronização de anúncios (`services/ads_sync.py`).

Produção roda **1 worker** (`render.yaml`), então existe uma cópia de cada laço. Mesmo assim,
cada um protege contra envio duplicado no banco, e isso precisa continuar valendo em qualquer
mudança:

- posts: `UPDATE ... WHERE status = 'scheduled'` e só publica quem pegou a linha;
- disparos: `SELECT ... FOR UPDATE SKIP LOCKED`;
- follow-ups: constraint única `uq_followup_original` (um follow-up por mensagem original).

O `docker-compose.yml` local sobe 4 workers, o que multiplica os laços sem necessidade.
Para testar agendamento, use `UVICORN_WORKERS=1`.

---

## Comandos

```bash
# Ambiente completo (Postgres + Redis + API + front)
docker compose up --build -d

# Backend
cd backend && pytest -q

# Frontend
cd frontend && npm run dev
cd frontend && npx tsc -b && npx vite build
```

---

## Arquivos grandes

`routes/marketing.py` (~1.700 linhas) e `routes/webhook.py` (~1.400) concentram muita coisa.
Ao mexer neles, vale separar em módulos por assunto em vez de continuar crescendo.
