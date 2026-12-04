"""Testes da identificação de atletas (etapa 04).

Rodar da raiz do repositório:  pytest
"""
import importlib.util
from pathlib import Path

import pandas as pd

ARQUIVO = Path(__file__).resolve().parents[1] / "pipeline" / "scripts" / "04_atletas.py"
_spec = importlib.util.spec_from_file_location("atletas", ARQUIVO)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def resultados(*regs):
    df = pd.DataFrame(regs, columns=["atleta_id", "ano", "faixa_min", "faixa_max"])
    return df.astype({"faixa_min": float, "faixa_max": float})


# --------------------------------------------------------- ano de nascimento
def test_nascimento_cruza_as_faixas():
    # 30-34 em 2024 -> 1989..1994 | 35-39 em 2026 -> 1986..1991 | juntas: 1989..1991
    est = mod.estimar_nascimento(resultados((1, 2024, 30, 34), (1, 2026, 35, 39)))
    assert est[1] == 1990


def test_faixa_aberta_estima_perto_do_inicio():
    """Regressão: com o limite artificial de 100 anos, quem só corria na faixa
    '80 ou mais' era estimado com uns 90 anos (106 resultados de 87 a 94 anos)."""
    est = mod.estimar_nascimento(resultados((7, 2024, 80, None)))
    assert est[7] == 1942  # 82 anos em 2024


def test_faixa_aberta_nao_atrapalha_a_fechada():
    # 60-64 em 2024 -> 1959..1964 | "60 ou mais" em 2025 -> até 1965: vale a fechada
    est = mod.estimar_nascimento(resultados((3, 2024, 60, 64), (3, 2025, 60, None)))
    assert 1961 <= est[3] <= 1962


def test_sem_faixa_fica_sem_estimativa():
    est = mod.estimar_nascimento(resultados((9, 2024, None, None)))
    assert pd.isna(est[9])


# --------------------------------------------------------- agrupamento
def test_agrupar_separa_pai_e_filho():
    """Mesmo nome, nascidos com 30 anos de diferença: duas pessoas, mesmo na mesma prova."""
    grupo = pd.DataFrame({
        "prova_id": [1, 1, 2],
        "nasc_min": [1965.0, 1995.0, 1965.0],
        "nasc_max": [1970.0, 2000.0, 1971.0],
    })
    pessoa = mod.agrupar(grupo)
    assert pessoa[0] == pessoa[2]
    assert pessoa[0] != pessoa[1]


def test_chave_nome_ignora_particulas_e_acentos():
    assert mod.chave_nome("Ana Exemplo de Souza") == mod.chave_nome("ANA EXEMPLO SOUZA")
    assert mod.chave_nome("JOSÉ DA SILVA") == mod.chave_nome("JOSE SILVA")
