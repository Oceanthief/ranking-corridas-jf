"""Testes do orquestrador (executar_tudo.py) e de compatibilidade de versões.

Rodar da raiz do repositório:  pytest
"""
import ast
import importlib.util
from pathlib import Path

import duckdb

PIPELINE = Path(__file__).resolve().parents[1] / "pipeline"
_spec = importlib.util.spec_from_file_location("executar_tudo", PIPELINE / "executar_tudo.py")
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def test_trocar_banco_substitui_e_descarta_wal_antigo(tmp_path):
    banco, novo = tmp_path / "ranking_pjf.duckdb", tmp_path / "ranking_pjf.novo.duckdb"
    banco.write_text("antigo")
    novo.write_text("novo")
    mod.wal(banco).write_text("log do banco antigo")  # se ficasse, seria aplicado ao banco novo
    mod.trocar_banco(novo, banco)
    assert banco.read_text() == "novo"
    assert not novo.exists()
    assert not mod.wal(banco).exists()


def test_resumo_funciona_no_duckdb_instalado(tmp_path):
    """Regressão: no DuckDB 2.0, con.sql(...).fetchone() deixou de existir."""
    banco = tmp_path / "b.duckdb"
    with duckdb.connect(str(banco)) as con:
        con.execute("CREATE TABLE dim_prova AS SELECT 1 AS prova_id, 2026 AS ano, 'X' AS prova_nome, "
                    "5.0 AS distancia_km, 'OFICIAL' AS status")
        con.execute("CREATE TABLE fato_resultado AS SELECT * FROM range(3)")
        con.execute("CREATE TABLE dim_atleta AS SELECT * FROM range(2)")
    r = mod.resumo(banco)
    assert (r["provas"], r["resultados"], r["atletas"]) == (1, 3, 2)


def test_nenhum_script_usa_fetchone():
    """No DuckDB 2.0, sql(...).fetchone() não existe e execute(...).fetchone() deixa o
    resultado pela metade, travando a consulta seguinte. Use fetchall()."""
    for arq in PIPELINE.rglob("*.py"):
        if ".venv" in arq.parts:
            continue
        arvore = ast.parse(arq.read_text(encoding="utf-8"))
        usos = [n.lineno for n in ast.walk(arvore) if isinstance(n, ast.Attribute) and n.attr == "fetchone"]
        assert not usos, f"{arq.name}, linhas {usos}"
