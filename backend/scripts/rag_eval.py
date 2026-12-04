"""
Mede a busca da base de conhecimento da IA com a SUA base e as SUAS perguntas.

Compara três jeitos de buscar, sobre os mesmos documentos:
  A  antes:   só significado (embeddings), corte fixo, sempre até 4 trechos, só a última mensagem
  B  agora:   significado + palavras (BM25), corte pelo melhor resultado, só a última mensagem
  C  agora:   o mesmo de B, com o contexto da conversa nas mensagens curtas

Para cada pergunta, a busca "acerta" se algum dos trechos escolhidos contém o que você disse que
a resposta precisa ter. Também mostra quanto texto vai para o modelo (quanto menos, mais barato).

Uso (dentro de backend/):
  set GEMINI_API_KEY=sua_chave        (só gera embeddings; o custo é desprezível)
  python scripts/rag_eval.py --docs C:\\caminho\\documentos --cases C:\\caminho\\perguntas.json

  --chunk-size 700 --overlap 100      testa trechos menores sem reindexar nada
  --show-misses                       mostra o que a busca trouxe nas perguntas que errou
  --grid                              varre os valores de corte para ajustar
  --fake-embeddings                   só testa o script, sem chave (NÃO mede qualidade)

Os documentos podem ser .pdf, .txt ou .md (uma pasta ou um arquivo). O arquivo de perguntas é um JSON,
veja scripts/rag_eval_exemplo.json. Guarde a sua base e as suas perguntas fora do repositório:
o repositório é público.

Os embeddings ficam em um cache local (scripts/.rag_eval_cache), então rodar de novo é instantâneo.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# Só para as configurações do sistema carregarem: o script não usa banco nem a API do Prospecta.
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
for _key, _value in {"META_APP_ID": "x", "META_APP_SECRET": "x", "META_WEBHOOK_VERIFY_TOKEN": "x",
                     "SECRET_KEY": "avaliacao_de_busca_32_caracteres_"}.items():
    os.environ.setdefault(_key, _value)
if not os.environ.get("FERNET_KEY"):
    from cryptography.fernet import Fernet
    os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

from app.core.config import settings  # noqa: E402
from app.services import gemini_service, rag_service  # noqa: E402

CHARS_PER_TOKEN = 3.2  # português, na estimativa do consumo de entrada do modelo
FAKE_DIMS = 256
DEFAULT_CACHE = BACKEND / "scripts" / ".rag_eval_cache"
fold = rag_service._fold


# ---------------------------------------------------------------------------
# Base de conhecimento e perguntas
# ---------------------------------------------------------------------------

def load_documents(path: Path) -> list[tuple[str, str]]:
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.suffix.lower() in (".pdf", ".txt", ".md"))
    if not files:
        raise SystemExit(f"Nenhum documento (.pdf, .txt ou .md) em {path}")
    docs = []
    for f in files:
        if f.suffix.lower() == ".pdf":
            text = rag_service.extract_pdf_text(f.read_bytes())
        else:
            raw = f.read_bytes()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", errors="replace")
        if text.strip():
            docs.append((f.name, text))
        else:
            print(f"Aviso: {f.name} não tem texto (PDF escaneado?) e foi ignorado.")
    return docs


def load_cases(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Não consegui ler as perguntas em {path}: {exc}")
    if not isinstance(data, list) or not data:
        raise SystemExit("O arquivo de perguntas precisa ser uma lista com pelo menos uma pergunta.")
    cases = []
    for n, raw in enumerate(data, 1):
        if not isinstance(raw, dict) or not str(raw.get("question", "")).strip():
            raise SystemExit(f"Pergunta {n}: falta o campo \"question\".")
        expect, expect_any = raw.get("expect"), raw.get("expect_any")
        if not (isinstance(expect, list) and expect) and not (isinstance(expect_any, list) and expect_any):
            raise SystemExit(f"Pergunta {n} ({raw['question']!r}): informe \"expect\" (todos os textos no mesmo trecho) "
                             f"ou \"expect_any\" (qualquer um deles).")
        cases.append({
            "question": raw["question"].strip(),
            "history": [str(h) for h in raw.get("history", [])],
            "last_ai": raw.get("last_ai"),
            "expect": [str(s) for s in expect or []],
            "expect_any": [str(s) for s in expect_any or []],
        })
    return cases


def is_hit(retrieved: list[str], case: dict) -> bool:
    folded = [fold(c) for c in retrieved]
    if case["expect"]:
        need = [fold(s) for s in case["expect"]]
        return any(all(n in f for n in need) for f in folded)
    need = [fold(s) for s in case["expect_any"]]
    return any(n in f for n in need for f in folded)


# ---------------------------------------------------------------------------
# Embeddings (com cache; "falsos" só para testar o script)
# ---------------------------------------------------------------------------

def fake_embedding(text: str) -> list[float]:
    vec = [0.0] * FAKE_DIMS
    for token in rag_service.tokenize(text):
        vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % FAKE_DIMS] += 1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


class Embedder:
    def __init__(self, api_key: str | None, cache_dir: Path, fake: bool):
        self.api_key, self.fake = api_key, fake
        self.path = cache_dir / f"emb-{settings.gemini_embedding_model}-{settings.gemini_embedding_dims}.json"
        self.cache: dict[str, list[float]] = {}
        if not fake and self.path.exists():
            self.cache = json.loads(self.path.read_text(encoding="utf-8"))

    @staticmethod
    def _key(task: str, text: str) -> str:
        return hashlib.sha1(f"{task}|{text}".encode()).hexdigest()

    async def many(self, texts: list[str], task: str) -> list[list[float]]:
        if self.fake:
            return [fake_embedding(t) for t in texts]
        missing = list(dict.fromkeys(t for t in texts if self._key(task, t) not in self.cache))
        for start in range(0, len(missing), rag_service.EMBED_BATCH):
            batch = missing[start:start + rag_service.EMBED_BATCH]
            for attempt in range(4):
                try:
                    vectors = await gemini_service.embed_texts(self.api_key, batch, task_type=task)
                    break
                except gemini_service.GeminiRateLimited:
                    if attempt == 3:
                        raise SystemExit("O Google recusou por excesso de chamadas (429). Tente de novo em alguns minutos.")
                    await asyncio.sleep(5 * (attempt + 1))
            for text, vec in zip(batch, vectors):
                self.cache[self._key(task, text)] = vec
        if missing:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache), encoding="utf-8")
        return [self.cache[self._key(task, t)] for t in texts]


# ---------------------------------------------------------------------------
# Avaliação
# ---------------------------------------------------------------------------

def summarize(results: list[tuple[bool, list[str]]]) -> dict:
    n = len(results)
    chars = sum(sum(len(c) for c in r) for _, r in results) / n
    return {"hits": sum(1 for h, _ in results if h), "n": n, "chunks": sum(len(r) for _, r in results) / n,
            "chars": chars, "tokens": chars / CHARS_PER_TOKEN}


async def evaluate(args, chunks: list[tuple[str, str]], cases: list[dict], embedder: Embedder) -> dict:
    contents = [c for _, c in chunks]
    if args.fake_embeddings:
        print("*** MODO DE TESTE: embeddings falsos. Os números abaixo NÃO medem a qualidade da busca. ***")
    else:
        print(f"Gerando embeddings de {len(contents)} trechos…")
    chunk_embs = await embedder.many(contents, "RETRIEVAL_DOCUMENT")

    searches = [rag_service.build_retrieval_query([c["question"]], c["history"], c["last_ai"]) for c in cases]
    q_embs = await embedder.many([c["question"] for c in cases], "RETRIEVAL_QUERY")
    ctx_embs = await embedder.many(searches, "RETRIEVAL_QUERY")

    def run(sem_gap: float, lex_keep: float):
        rows = {"A": [], "B": [], "C": []}
        details = []
        for case, search, qe, ce in zip(cases, searches, q_embs, ctx_embs):
            a = rag_service.rank_semantic_only(contents, chunk_embs, qe, args.top_k)
            b = rag_service.rank_chunks(contents, chunk_embs, qe, case["question"], args.top_k,
                                        sem_gap=sem_gap, lex_keep=lex_keep)
            c = rag_service.rank_chunks(contents, chunk_embs, ce, search, args.top_k,
                                        sem_gap=sem_gap, lex_keep=lex_keep)
            for key, hits in (("A", a), ("B", b), ("C", c)):
                rows[key].append((is_hit([h.content for h in hits], case), [h.content for h in hits]))
            details.append((case, a, b, c))
        return {k: summarize(v) for k, v in rows.items()}, rows, details

    summary, rows, details = run(args.sem_gap, args.lex_keep)

    n_docs = len({s for s, _ in chunks})
    avg_len = sum(len(c) for c in contents) / len(contents)
    with_ctx = sum(1 for c in cases if c["history"] or c["last_ai"])
    print(f"\nBase: {n_docs} documento(s), {len(contents)} trechos (média de {avg_len:,.0f} caracteres; "
          f"trechos de {args.chunk_size} com sobreposição de {args.overlap})")
    print(f"Perguntas: {len(cases)} ({with_ctx} com contexto de conversa). Corte: gap de significado {args.sem_gap}, "
          f"palavras {args.lex_keep}, máximo de {args.top_k} trechos\n")

    names = {"A": "antes (só significado, corte fixo)", "B": "agora, só a última mensagem", "C": "agora, com contexto da conversa"}
    print(f"   {'':36} {'acertos':>13} {'trechos':>9} {'caracteres':>11} {'tokens est.':>12}")
    for key in "ABC":
        s = summary[key]
        print(f"   {key}  {names[key]:33} {s['hits']:>5}/{s['n']:<3} {s['hits']/s['n']:>4.0%} {s['chunks']:>8.1f} "
              f"{s['chars']:>11,.0f} {s['tokens']:>12,.0f}")
    base, now = summary["A"]["tokens"], summary["C"]["tokens"]
    if base:
        print(f"\n   Contexto enviado ao modelo por resposta: {now - base:+,.0f} tokens ({(now - base) / base:+.0%}) de A para C")

    print("\nPor pergunta (✓ achou, ✗ não achou):")
    for i, (case, a, b, c) in enumerate(details, 1):
        flags = " ".join(f"{k}{'✓' if rows[k][i - 1][0] else '✗'}" for k in "ABC")
        tag = "  [com contexto]" if case["history"] or case["last_ai"] else ""
        print(f"  {i:>2}. {flags}  {case['question'][:70]}{tag}")

    if args.show_misses:
        for i, (case, a, b, c) in enumerate(details, 1):
            if rows["C"][i - 1][0]:
                continue
            need = case["expect"] or case["expect_any"]
            print(f"\n--- Pergunta {i} errou em C: {case['question']!r}\n    precisava de: {need} "
                  f"({'todos' if case['expect'] else 'qualquer um'})")
            for h in c:
                print(f"    veio (significado {h.sem:.2f}, palavras {h.lex:.1f}): {h.content[:110]!r}…")
            if not c:
                print("    veio: nada")
            missing = [t for t in (case["expect"] or case["expect_any"]) if not any(fold(t) in fold(x) for x in contents)]
            if missing:
                print(f"    ATENÇÃO: {missing} não aparece em nenhum trecho da base (a base não tem essa resposta?)")

    if args.grid:
        print("\nVarredura de corte (variante C): acertos / tokens estimados por resposta")
        gaps, keeps = (0.04, 0.08, 0.12, 0.20), (0.3, 0.5, 0.7)
        corner = "gap / palavras"
        print(f"   {corner:>16}" + "".join(f"{k:>16}" for k in keeps))
        for gap in gaps:
            line = f"   {gap:>16}"
            for keep in keeps:
                s = run(gap, keep)[0]["C"]
                line += f"{s['hits']:>6}/{s['n']:<3} {s['tokens']:>5,.0f}"
            print(line)
    return summary


def main(argv: list[str] | None = None) -> dict:
    p = argparse.ArgumentParser(description="Mede a busca da base de conhecimento da IA.")
    p.add_argument("--docs", required=True, type=Path, help="pasta ou arquivo (.pdf, .txt, .md)")
    p.add_argument("--cases", required=True, type=Path, help="JSON com as perguntas")
    p.add_argument("--chunk-size", type=int, default=rag_service.CHUNK_SIZE_CHARS)
    p.add_argument("--overlap", type=int, default=rag_service.CHUNK_OVERLAP_CHARS)
    p.add_argument("--top-k", type=int, default=4)
    p.add_argument("--sem-gap", type=float, default=rag_service.SEM_GAP)
    p.add_argument("--lex-keep", type=float, default=rag_service.LEX_KEEP)
    p.add_argument("--show-misses", action="store_true")
    p.add_argument("--grid", action="store_true")
    p.add_argument("--fake-embeddings", action="store_true", help="só testa o script; não mede qualidade")
    p.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    args = p.parse_args(argv)

    api_key = None
    if not args.fake_embeddings:
        api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEYS", "").split(",")[0]).strip()
        if not api_key:
            raise SystemExit("Defina GEMINI_API_KEY (ou use --fake-embeddings só para testar o script).")

    docs = load_documents(args.docs)
    chunks = [(name, c) for name, text in docs for c in rag_service.chunk_text(text, args.chunk_size, args.overlap)]
    if not chunks:
        raise SystemExit("Os documentos não geraram nenhum trecho.")
    cases = load_cases(args.cases)
    started = time.time()
    summary = asyncio.run(evaluate(args, chunks, cases, Embedder(api_key, args.cache_dir, args.fake_embeddings)))
    print(f"\nConcluído em {time.time() - started:.0f} s.")
    if args.fake_embeddings:
        print("Lembrete: embeddings falsos só provam que o script roda. Para medir de verdade, use a sua chave.")
    return summary


if __name__ == "__main__":
    main()
