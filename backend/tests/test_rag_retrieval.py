"""
Busca da base de conhecimento: palavras (BM25) + significado (cosseno), contexto da conversa,
corte pelo que está perto do melhor e fallback sem embedding.

Os vetores dos testes têm cosseno exato com a pergunta [1, 0]: emb(0.8) → cosseno 0,8.
"""
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import settings
from app.models.account import Account
from app.models.ai import KnowledgeChunk, KnowledgeDoc
from app.services import ai_agent, rag_service

Q = [1.0, 0.0]


def emb(cos: float) -> list[float]:
    return [cos, math.sqrt(max(0.0, 1 - cos * cos))]


def contents_of(hits) -> list[str]:
    return [h.content for h in hits]


# ---------------------------------------------------------------------------
# Palavras
# ---------------------------------------------------------------------------

def test_tokenize_folds_accents_drops_empty_words_and_plurals():
    assert rag_service.tokenize("Quais são os Preços dos planos? Código XJ-900") == ["preco", "plano", "codigo", "xj", "900"]
    assert rag_service.tokenize("Bom dia! Gostaria de saber") == []  # só cumprimento e pedido


def test_bm25_prefers_the_chunk_with_the_rare_word():
    docs = [
        "Plano Essencial com atendimento no WhatsApp",
        "Planos Profissional com atendimento e anúncios",  # plural também conta
        "Garantia do modelo XJ-900: 12 meses",
    ]
    scores, rare = rag_service._bm25({"xj", "900", "plano"}, docs)
    assert scores[2] > scores[0] and scores[2] > scores[1]
    assert rare == [False, False, True]  # "plano" está em 2 de 3 trechos; "xj" só em 1


# ---------------------------------------------------------------------------
# Pergunta da busca (contexto da conversa)
# ---------------------------------------------------------------------------

def test_short_message_borrows_the_conversation_context():
    q = rag_service.build_retrieval_query(
        ["e o prazo?"], ["oi", "quero saber do plano profissional", "ele é bom?"], "O Profissional custa R$ 297 por mês.",
    )
    assert q.splitlines() == ["quero saber do plano profissional", "ele é bom?", "O Profissional custa R$ 297 por mês.", "e o prazo?"]


def test_long_question_searches_only_for_itself():
    long_q = "Quais formas de pagamento vocês aceitam para o plano anual da empresa?"
    assert rag_service.build_retrieval_query([long_q], ["oi"], "resposta anterior") == long_q


def test_no_context_available_keeps_the_question():
    assert rag_service.build_retrieval_query(["quanto custa?"]) == "quanto custa?"
    assert rag_service.build_retrieval_query(["a", "b"]) == "a\nb"


# ---------------------------------------------------------------------------
# Escolha dos trechos
# ---------------------------------------------------------------------------

def test_exact_code_is_found_even_when_meaning_does_not_match():
    contents = ["Manual de instalação do modelo XJ-900: ligue o cabo na tomada.", "Política de troca em até 7 dias."]
    embs = [emb(0.10), emb(0.50)]  # o manual "parece" pouco com a pergunta; a política parece mais

    legacy = rag_service.rank_semantic_only(contents, embs, Q)
    assert contents_of(legacy) == [contents[1]]  # o código exato passa batido

    hits = rag_service.rank_chunks(contents, embs, Q, "como instalar o XJ-900", top_k=4)
    assert contents_of(hits)[0] == contents[0]  # a palavra rara resgata o manual e o põe em primeiro


def test_single_standout_chunk_is_sent_alone():
    contents = ["trecho A", "trecho B", "trecho C"]
    hits = rag_service.rank_chunks(contents, [emb(0.80), emb(0.55), emb(0.45)], Q, "", top_k=4)
    assert contents_of(hits) == ["trecho A"]  # B e C passam do piso, mas estão longe do melhor


def test_close_chunks_are_all_sent_up_to_top_k():
    contents = ["A", "B", "C", "D"]
    embs = [emb(0.80), emb(0.78), emb(0.75), emb(0.50)]
    assert contents_of(rag_service.rank_chunks(contents, embs, Q, "", top_k=4)) == ["A", "B", "C"]
    assert contents_of(rag_service.rank_chunks(contents, embs, Q, "", top_k=2)) == ["A", "B"]


def test_unrelated_question_returns_nothing():
    contents = ["Horário de funcionamento", "Preço da consulta"]
    assert rag_service.rank_chunks(contents, [emb(0.10), emb(0.20)], Q, "qual a cor do céu azul", top_k=4) == []


def test_without_embedding_it_falls_back_to_words():
    contents = ["Consulta custa R$ 200", "Abrimos às 8h de segunda a sexta"]
    hits = rag_service.rank_chunks(contents, [emb(0.5), emb(0.5)], [], "qual o horário de abertura", top_k=4)
    assert contents_of(hits) == []  # "horário" e "abertura" não aparecem: nada a oferecer
    hits = rag_service.rank_chunks(contents, [emb(0.5), emb(0.5)], [], "quanto custa a consulta", top_k=4)
    assert contents_of(hits) == ["Consulta custa R$ 200"]


def test_empty_knowledge_base():
    assert rag_service.rank_chunks([], [], Q, "qualquer coisa") == []


# ---------------------------------------------------------------------------
# Caminho completo pelo banco e pela resposta da IA
# ---------------------------------------------------------------------------

async def _kb(db_session, items: list[tuple[str, list[float]]]) -> Account:
    account = Account(brand_name="Clínica Teste")
    db_session.add(account)
    await db_session.flush()
    doc = KnowledgeDoc(account_id=account.id, filename="base.pdf", status="ready", chunk_count=len(items))
    db_session.add(doc)
    await db_session.flush()
    for i, (content, vector) in enumerate(items):
        db_session.add(KnowledgeChunk(doc_id=doc.id, account_id=account.id, chunk_index=i, content=content,
                                      embedding=vector, embedding_model=settings.gemini_embedding_model))
    await db_session.flush()
    return account


@pytest.mark.asyncio
async def test_retrieve_from_the_database_uses_words_and_meaning(db_session):
    account = await _kb(db_session, [
        ("Garantia do modelo XJ-900 é de 12 meses.", emb(0.10)),
        ("Trocas em até 7 dias.", emb(0.50)),
    ])
    assert await rag_service.retrieve(db_session, account.id, Q) == ["Trocas em até 7 dias."]  # só significado, como antes
    found = await rag_service.retrieve(db_session, account.id, Q, query_text="garantia XJ-900")
    assert found[0] == "Garantia do modelo XJ-900 é de 12 meses."


def _history(pending: list[str], turns: list[tuple[str, str]]):
    msgs = [SimpleNamespace(direction=d, text=t) for d, t in turns]
    return {"pending": pending, "turns": msgs}


@pytest.mark.asyncio
async def test_ai_reply_searches_with_the_conversation_context(db_session):
    account = await _kb(db_session, [("Prazo de entrega do plano Profissional: 5 dias úteis.", emb(0.9))])
    cfg = SimpleNamespace(account_id=account.id, rag_top_k=4)
    history = _history(["e o prazo?"], [
        ("inbound", "quero saber do plano profissional"),
        ("outbound", "O Profissional custa R$ 297 por mês."),
        ("inbound", "e o prazo?"),
    ])
    with patch("app.services.gemini_service.embed_query", new_callable=AsyncMock, return_value=Q) as embed:
        contents = await ai_agent._build_contents(db_session, cfg, "KEY", history)

    searched = embed.await_args.args[1]
    assert "plano profissional" in searched and "R$ 297" in searched and searched.endswith("e o prazo?")
    assert "Prazo de entrega do plano Profissional" in contents[0]["parts"][0]["text"]
    assert contents[-1]["parts"][0]["text"].startswith("e o prazo?")  # a pergunta enviada ao modelo continua a mesma


@pytest.mark.asyncio
async def test_ai_reply_still_gets_context_when_the_embedding_call_fails(db_session):
    account = await _kb(db_session, [("A consulta custa R$ 200 e dura 40 minutos.", emb(0.5))])
    cfg = SimpleNamespace(account_id=account.id, rag_top_k=4)
    history = _history(["quanto custa a consulta?"], [("inbound", "quanto custa a consulta?")])
    with patch("app.services.gemini_service.embed_query", new_callable=AsyncMock, side_effect=RuntimeError("429")):
        contents = await ai_agent._build_contents(db_session, cfg, "KEY", history)
    assert "A consulta custa R$ 200" in contents[0]["parts"][0]["text"]  # buscou só por palavras
