"""O script scripts/rag_eval.py não depende de chave nem de banco no modo de teste: este teste garante que ele continua rodando."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "rag_eval.py"


@pytest.fixture(scope="module")
def rag_eval():
    spec = importlib.util.spec_from_file_location("rag_eval", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _setup(tmp_path: Path, cases: list[dict]) -> list[str]:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "planos.txt").write_text(
        "Plano Profissional: R$ 297 por mês, 5 usuários.\n\nPrazo de implantação: 2 dias úteis.", encoding="utf-8")
    (docs / "manual.md").write_text("Manual do modelo XJ-900. A garantia do XJ-900 é de 12 meses.", encoding="utf-8")
    cases_file = tmp_path / "perguntas.json"
    cases_file.write_text(json.dumps(cases), encoding="utf-8")
    return ["--docs", str(docs), "--cases", str(cases_file), "--fake-embeddings", "--cache-dir", str(tmp_path / "cache")]


def test_runs_end_to_end_and_reports_the_three_variants(rag_eval, tmp_path, capsys):
    argv = _setup(tmp_path, [
        {"question": "quanto custa o plano profissional?", "expect": ["Profissional", "297"]},
        {"question": "e o prazo?", "history": ["quero saber do profissional"], "last_ai": "O Profissional custa R$ 297.",
         "expect_any": ["dias úteis"]},
        {"question": "garantia do XJ-900", "expect": ["XJ-900", "12 meses"]},
    ])
    summary = rag_eval.main(argv + ["--show-misses", "--grid"])
    out = capsys.readouterr().out

    assert set(summary) == {"A", "B", "C"} and summary["C"]["n"] == 3
    assert summary["C"]["hits"] == 3  # base de teste: a palavra rara e o contexto resolvem os três casos
    assert "MODO DE TESTE" in out and "com contexto da conversa" in out and "Varredura de corte" in out


def test_accent_and_case_do_not_matter_when_checking_the_expected_text(rag_eval):
    case = {"expect": ["DIAS UTEIS"], "expect_any": []}
    assert rag_eval.is_hit(["entrega em 2 dias úteis"], case)
    assert not rag_eval.is_hit(["entrega em 2 semanas"], case)
    assert rag_eval.is_hit(["tem Pix"], {"expect": [], "expect_any": ["cartão", "pix"]})


def test_bad_cases_file_gets_a_clear_message(rag_eval, tmp_path):
    bad = tmp_path / "ruim.json"
    bad.write_text(json.dumps([{"question": "sem o que esperar"}]), encoding="utf-8")
    with pytest.raises(SystemExit, match="expect"):
        rag_eval.load_cases(bad)
    bad.write_text("não é json", encoding="utf-8")
    with pytest.raises(SystemExit, match="Não consegui ler"):
        rag_eval.load_cases(bad)


def test_needs_a_key_unless_in_test_mode(rag_eval, tmp_path, monkeypatch):
    argv = _setup(tmp_path, [{"question": "x", "expect": ["y"]}])
    argv.remove("--fake-embeddings")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    with pytest.raises(SystemExit, match="GEMINI_API_KEY"):
        rag_eval.main(argv)
