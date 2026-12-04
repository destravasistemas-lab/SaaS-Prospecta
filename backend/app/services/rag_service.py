"""
RAG — base de conhecimento por tenant: PDF → texto → chunks → embeddings →
recuperação híbrida: significado (cosseno) + palavras (BM25, a versão melhorada do TF-IDF),
fundidos por posição (RRF) e cortados pelo que é próximo do melhor resultado.

Os embeddings ficam como JSON no Postgres e a similaridade é computada em
Python: para o volume típico de uma base de conhecimento (milhares de chunks
por tenant) isso resolve em milissegundos e dispensa a extensão pgvector —
funciona em qualquer Postgres (local, Neon, RDS). Trocar por pgvector depois
é só substituir `retrieve()`.
"""
import io
import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import or_, select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai import KnowledgeDoc, KnowledgeChunk
from app.services import gemini_service

logger = logging.getLogger(__name__)

# ~500 tokens por chunk com overlap de ~50 tokens (1 token ≈ 4 chars em pt-BR)
CHUNK_SIZE_CHARS = 2000
CHUNK_OVERLAP_CHARS = 200
EMBED_BATCH = 50

# --- Busca híbrida: valores iniciais, ainda NÃO calibrados. Meça e ajuste com scripts/rag_eval.py (--grid) ---
SEM_FLOOR = 0.30      # cosseno abaixo disso não tem relação com a pergunta (o mesmo corte de antes)
SEM_GAP = 0.08        # entram só trechos até 0,08 de cosseno abaixo do melhor...
LEX_KEEP = 0.5        # ...ou com pelo menos metade da nota por palavras do melhor
RARE_SHARE = 0.10     # palavra "rara": está em até 10% dos trechos (no mínimo 1); acha código e nome
RRF_K = 60            # constante da fusão por posição (valor padrão da técnica)
BM25_K1, BM25_B = 1.5, 0.75
SHORT_QUERY_WORDS = 6  # pergunta curta ("e o prazo?") só faz sentido com o contexto da conversa


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extrai o texto de todas as páginas do PDF."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # página corrompida não derruba o documento
            pages.append("")
    return "\n\n".join(pages).strip()


def chunk_text(text: str, size: int = CHUNK_SIZE_CHARS, overlap: int = CHUNK_OVERLAP_CHARS) -> list[str]:
    """
    Divide o texto em janelas com overlap, preferindo quebrar em fim de
    parágrafo/frase para não cortar ideias no meio.
    """
    text = " ".join(text.split())  # normaliza espaços
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        window = text[start:end]
        if end < len(text):
            # tenta quebrar no último ponto final ou quebra "natural" da janela
            cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "), window.rfind("\n"))
            if cut > size // 2:
                end = start + cut + 1
                window = text[start:end]
        chunks.append(window.strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# ---------------------------------------------------------------------------
# Palavras: normalização e BM25
# ---------------------------------------------------------------------------

# Sem acento, minúsculas. Inclui cumprimentos e verbos de pedido, que não dizem o assunto.
_STOPWORDS = frozenset("""
a o as os um uma uns umas de do da dos das em no na nos nas num numa por para pra pro com sem sob sobre
entre ate ao aos ou mas que se como quando onde qual quais quem quanto quanta quantos quantas eu voce voces
vc vcs ele ela eles elas me te lhe meu minha meus minhas seu sua seus suas nosso nossa esse essa esses essas
isso este esta estes estas isto aquele aquela aquilo ser sao foi era eh ta tem tinha ter tenho ha ja nao sim
tambem muito muita mais menos so pode podem poderia posso gostaria queria quero saber favor bom boa dia
tarde noite ola oi obrigado obrigada ok entao ainda la aqui ai vai vou fazer faz fica ficar estou estao pois
porque porem tipo coisa algo alguma algum
""".split())
_WORD = re.compile(r"[a-z0-9]+")


def _fold(text: str) -> str:
    """Minúsculas e sem acento (rápido: tudo em C)."""
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


def tokenize(text: str) -> list[str]:
    """Palavras úteis do texto: sem acento, sem palavras vazias e com o plural simplificado."""
    out = []
    for word in _WORD.findall(_fold(text)):
        if len(word) < 2 or word in _STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]  # preços → preco, planos → plano
        out.append(word)
    return out


def _bm25(query_terms: set[str], texts: list[str]) -> tuple[list[float], list[bool]]:
    """
    Nota BM25 de cada trecho e se ele contém alguma palavra rara da pergunta.

    Roda a cada resposta da IA sobre todos os trechos do cliente, então só conta as palavras da
    pergunta (singular ou plural, como estão escritas) em vez de normalizar o trecho inteiro.
    """
    n = len(texts)
    lengths: list[int] = []
    tfs: list[dict[str, int]] = []
    for text in texts:
        words = _WORD.findall(_fold(text))
        lengths.append(len(words))
        counts = Counter(words)
        tfs.append({t: c for t in query_terms if (c := counts[t] + counts[t + "s"])})
    avg = (sum(lengths) / n) or 1.0
    df: Counter = Counter()
    for tf in tfs:
        df.update(tf.keys())
    idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
    rare_limit = max(1, int(n * RARE_SHARE))
    rare = {t for t, c in df.items() if c <= rare_limit}
    scores, rare_hit = [], []
    for tf, length in zip(tfs, lengths):
        score = 0.0
        for term, freq in tf.items():
            score += idf[term] * (freq * (BM25_K1 + 1)) / (freq + BM25_K1 * (1 - BM25_B + BM25_B * length / avg))
        scores.append(score)
        rare_hit.append(any(t in rare for t in tf))
    return scores, rare_hit


@dataclass(frozen=True)
class Hit:
    content: str
    sem: float    # cosseno com a pergunta
    lex: float    # nota BM25 (0 = nenhuma palavra em comum)
    score: float  # nota da fusão: maior é melhor


def rank_semantic_only(contents: list[str], embeddings: list[list[float] | None],
                       query_embedding: list[float], top_k: int = 4) -> list[Hit]:
    """Comportamento anterior (só significado, corte fixo). Fica para o script medir o ganho."""
    scored = [(cosine_similarity(query_embedding, e or []), c) for c, e in zip(contents, embeddings)]
    scored.sort(key=lambda t: t[0], reverse=True)
    return [Hit(c, s, 0.0, s) for s, c in scored[:top_k] if s > SEM_FLOOR]


def rank_chunks(
    contents: list[str],
    embeddings: list[list[float] | None],
    query_embedding: list[float],
    query_text: str = "",
    top_k: int = 4,
    *,
    sem_floor: float = SEM_FLOOR,
    sem_gap: float = SEM_GAP,
    lex_keep: float = LEX_KEEP,
) -> list[Hit]:
    """
    Escolhe os trechos para a resposta.

    1. Candidatos: tem relação de significado (cosseno acima do piso) ou contém uma palavra rara
       da pergunta (código, nome, preço exato, que o significado não pega).
    2. Ordem: fusão por posição (RRF) do ranking por significado com o ranking por palavras.
    3. Corte: o primeiro sempre entra; os demais só se estiverem perto do melhor em significado
       ou em palavras. Quando um trecho se destaca, vai um só (menos tokens, menos distração).
    Sem embedding (API do Google fora do ar), cai para só palavras.
    """
    n = len(contents)
    if n == 0 or top_k < 1:
        return []
    have_emb = bool(query_embedding)
    sem = [cosine_similarity(query_embedding, e or []) if have_emb else 0.0 for e in embeddings]

    q_terms = set(tokenize(query_text))
    if q_terms:
        lex, rare = _bm25(q_terms, contents)
    else:
        lex, rare = [0.0] * n, [False] * n
    best_sem = max(sem) if have_emb else 0.0
    best_lex = max(lex)

    if have_emb:
        eligible = [i for i in range(n) if sem[i] > sem_floor or rare[i]]
    else:
        eligible = [i for i in range(n) if lex[i] > 0]
    if not eligible:
        return []

    rank_sem = {i: r for r, i in enumerate(sorted(range(n), key=lambda i: -sem[i]), 1)} if have_emb else {}
    rank_lex = {i: r for r, i in enumerate(
        (i for i in sorted(range(n), key=lambda i: -lex[i]) if lex[i] > 0), 1)}

    def fused(i: int) -> float:
        return (1 / (RRF_K + rank_sem[i]) if i in rank_sem else 0.0) + (1 / (RRF_K + rank_lex[i]) if i in rank_lex else 0.0)

    kept: list[int] = []
    for i in sorted(eligible, key=lambda i: (-fused(i), -sem[i], i)):
        if kept:
            near_sem = have_emb and sem[i] >= best_sem - sem_gap
            near_lex = best_lex > 0 and lex[i] >= lex_keep * best_lex
            if not (near_sem or near_lex):
                continue
        kept.append(i)
        if len(kept) == top_k:
            break
    return [Hit(contents[i], sem[i], lex[i], fused(i)) for i in kept]


def build_retrieval_query(pending: list[str], earlier_customer: list[str] | None = None,
                          last_ai: str | None = None) -> str:
    """
    Texto da busca. Mensagem curta de WhatsApp ("e o prazo?", "tem desconto?") não diz o assunto
    sozinha: junta as duas mensagens anteriores do cliente e o fim da última resposta da IA.
    Pergunta longa e completa busca só por ela.
    """
    question = "\n".join(p.strip() for p in pending if p and p.strip())
    if len(question.split()) > SHORT_QUERY_WORDS:
        return question
    context = [m.strip() for m in (earlier_customer or [])[-2:] if m and m.strip()]
    if last_ai and last_ai.strip():
        context.append(last_ai.strip()[:240])
    return "\n".join(context + ([question] if question else []))


async def index_document(
    db: AsyncSession,
    api_key: str,
    doc: KnowledgeDoc,
    pdf_bytes: bytes,
) -> None:
    """Processa o PDF: extrai texto, gera chunks + embeddings e persiste."""
    try:
        text = extract_pdf_text(pdf_bytes)
        if not text:
            raise ValueError("Não foi possível extrair texto do PDF (pode ser um PDF escaneado/imagem).")

        chunks = chunk_text(text)
        # limpa qualquer indexação anterior (reindex)
        await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc.id))

        for batch_start in range(0, len(chunks), EMBED_BATCH):
            batch = chunks[batch_start:batch_start + EMBED_BATCH]
            embeddings = await gemini_service.embed_texts(api_key, batch)
            for i, (content, emb) in enumerate(zip(batch, embeddings)):
                db.add(KnowledgeChunk(
                    doc_id=doc.id,
                    account_id=doc.account_id,
                    chunk_index=batch_start + i,
                    content=content,
                    embedding=emb,
                    embedding_model=settings.gemini_embedding_model,
                ))

        doc.status = "ready"
        doc.chunk_count = len(chunks)
        doc.error = None
        await db.flush()
        logger.info("RAG: doc %s indexado (%d chunks)", doc.filename, len(chunks))
    except Exception as exc:
        doc.status = "failed"
        doc.error = str(exc)[:500]
        await db.flush()
        logger.warning("RAG: falha ao indexar %s: %s", doc.filename, exc)


async def refresh_stale(db: AsyncSession, account_id: str, api_key: str, limit: int = 200) -> int:
    """Refaz os embeddings de trechos gerados por outro modelo (troca de modelo de embedding)."""
    stale = (await db.execute(
        select(KnowledgeChunk)
        .join(KnowledgeDoc, KnowledgeDoc.id == KnowledgeChunk.doc_id)
        .where(
            KnowledgeChunk.account_id == account_id,
            KnowledgeDoc.status == "ready",
            or_(KnowledgeChunk.embedding_model.is_(None),
                KnowledgeChunk.embedding_model != settings.gemini_embedding_model),
        )
        .order_by(KnowledgeChunk.id)
        .limit(limit)
    )).scalars().all()
    for start in range(0, len(stale), EMBED_BATCH):
        batch = stale[start:start + EMBED_BATCH]
        embeddings = await gemini_service.embed_texts(api_key, [c.content for c in batch])
        for chunk, emb in zip(batch, embeddings):
            chunk.embedding = emb
            chunk.embedding_model = settings.gemini_embedding_model
        await db.flush()
    if stale:
        logger.info("RAG: %d trechos reindexados com %s", len(stale), settings.gemini_embedding_model)
    return len(stale)


async def retrieve(
    db: AsyncSession,
    account_id: str,
    query_embedding: list[float],
    top_k: int = 4,
    query_text: str = "",
) -> list[str]:
    """Trechos mais relevantes do tenant (só de documentos prontos), por significado e por palavras."""
    if not query_embedding and not query_text.strip():
        return []
    rows = (await db.execute(
        select(KnowledgeChunk.content, KnowledgeChunk.embedding)
        .join(KnowledgeDoc, KnowledgeDoc.id == KnowledgeChunk.doc_id)
        .where(
            KnowledgeChunk.account_id == account_id,
            KnowledgeDoc.status == "ready",
            KnowledgeChunk.embedding_model == settings.gemini_embedding_model,
        )
    )).all()

    hits = rank_chunks([content for content, _ in rows], [emb for _, emb in rows],
                       query_embedding, query_text, top_k)
    return [h.content for h in hits]
