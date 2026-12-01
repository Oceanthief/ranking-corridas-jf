"""Testes da modelagem (etapa 03): oficial x extraoficial, conferência site x banco e
curadoria de séries.

Rodar da raiz do repositório:  pytest
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ARQUIVO = Path(__file__).resolve().parents[1] / "pipeline" / "scripts" / "03_modelagem_duckdb.py"
_spec = importlib.util.spec_from_file_location("modelagem", ARQUIVO)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


# --------------------------------------------------------- oficial x extraoficial
def linhas(*regs):
    cols = ["ano", "prova_nome", "distancia_km", "tipo", "sexo", "pdf_status", "atleta"]
    return pd.DataFrame(regs, columns=cols)


def test_oficial_substitui_extraoficial_so_no_sexo_homologado():
    """A PJF pode homologar o feminino antes do masculino: o masculino extraoficial
    tem que continuar no banco até sair o oficial dele."""
    df = linhas(
        (2026, "X", 5.0, "GERAL", "F", "OFICIAL", "ANA"),
        (2026, "X", 5.0, "GERAL", "F", "EXTRAOFICIAL", "ANA"),
        (2026, "X", 5.0, "GERAL", "M", "EXTRAOFICIAL", "JOAO"),
    )
    mantidas, descartadas = mod.descartar_extraoficiais(df)
    assert list(descartadas["atleta"]) == ["ANA"]
    assert sorted(zip(mantidas["sexo"], mantidas["pdf_status"])) == [("F", "OFICIAL"), ("M", "EXTRAOFICIAL")]


def test_extraoficial_sem_sexo_segue_a_classificacao_inteira():
    df = linhas(
        (2023, "X", 5.0, "PCD", "F", "OFICIAL", "ANA"),
        (2023, "X", 5.0, "PCD", None, "EXTRAOFICIAL", "ANA"),
    )
    _, descartadas = mod.descartar_extraoficiais(df)
    assert len(descartadas) == 1


def test_oficial_de_uma_classificacao_nao_derruba_outra():
    df = linhas(
        (2026, "X", 5.0, "GERAL", "F", "OFICIAL", "ANA"),
        (2026, "X", 5.0, "FAIXA", "F", "EXTRAOFICIAL", "ANA"),
    )
    _, descartadas = mod.descartar_extraoficiais(df)
    assert descartadas.empty


def test_prova_so_e_oficial_quando_todas_as_listas_sao():
    assert mod.status_da_prova(pd.Series(["OFICIAL", "OFICIAL"])) == "OFICIAL"
    assert mod.status_da_prova(pd.Series(["OFICIAL", "EXTRAOFICIAL"])) == "EXTRAOFICIAL"


# --------------------------------------------------------- site x banco
@pytest.mark.parametrize("site, pdf, esperado", [
    # o caso real: o link da Cortes Villela 2022 leva aos PDFs da Tecnobit
    ("5ª Corrida do Laboratório Cortes Villela", "VI CORRIDA TECNOBIT NIGHT RUN", False),
    ("Corrida Solidária da Associação dos Cegos", "13ª CORRIDA SOLIDÁRIA OUTUBRO ROSA / ASCOMCER", False),
    ("VI Corrida Tecnobit Night Run - 2º Resultado extra oficial - Atualizado: 11/07/2022",
     "VI CORRIDA TECNOBIT NIGHT RUN", True),
    ("Meia Maratona - Prova 21 Km", "MEIA MARATONA DE JUIZ DE FORA 2024", True),
    ("8ª Corrida da Saúde Suprema", "8ª CORRIDA DA SÁUDE SUPREMA", True),
    # sem palavra que distinga a prova: não acusa (o objetivo é pegar o PDF trocado)
    ("1ª Corrida Night Run 5K", "NIGHT RUN 5K - MEIA MARATONA DE JUIZ DE FORA - 5K", True),
])
def test_titulo_confere(site, pdf, esperado):
    assert mod.titulo_confere(site, pdf) is esperado


def catalogo(*regs):
    return pd.DataFrame(regs, columns=["ano", "prova", "secao", "arquivo"])


def test_prova_do_site_sem_resultado_e_apontada():
    cat = catalogo(
        (2022, "VI Corrida Tecnobit Night Run", "GERAL", "tec_geral.pdf"),
        (2022, "VI Corrida Tecnobit Night Run", "FAIXA ETÁRIA", "tec_faixa.pdf"),
        (2022, "5ª Corrida do Laboratório Cortes Villela", "GERAL", "cv_geral.pdf"),
        (2022, "5ª Corrida do Laboratório Cortes Villela", "EQUIPES", "cv_equipes.pdf"),
    )
    faltando = mod.provas_do_site_sem_resultado(
        cat, arquivos_no_banco={"tec_geral.pdf"},
        arquivos_em_disco={"tec_geral.pdf", "tec_faixa.pdf", "cv_geral.pdf", "cv_equipes.pdf"})
    assert list(faltando["prova_site"]) == ["5ª Corrida do Laboratório Cortes Villela"]


def test_geral_nao_baixado_nao_e_cobrado():
    """Sem o PDF do Geral em disco (ex.: link ainda não publicado), não há o que conferir."""
    cat = catalogo((2024, "Corrida X - 5km", "GERAL", "x.pdf"))
    assert mod.provas_do_site_sem_resultado(cat, set(), arquivos_em_disco=set()).empty


def test_cabecalho_com_data_de_atualizacao_e_a_mesma_prova():
    cat = catalogo(
        (2022, "10ª Corrida do Rodoviário - Atualizado em 19/09/2022", "GERAL", "a.pdf"),
        (2022, "10ª Corrida do Rodoviário", "GERAL", "b.pdf"),  # o mesmo cabeçalho, antes da atualização
    )
    assert mod.provas_do_site_sem_resultado(cat, {"a.pdf"}, {"a.pdf", "b.pdf"}).empty


def test_trava_para_e_excecao_documentada_libera(tmp_path, monkeypatch):
    pdfs = tmp_path / "raw" / "pdfs" / "2022"
    pdfs.mkdir(parents=True)
    for nome in ("tec_geral.pdf", "cv_geral.pdf"):
        (pdfs / nome).write_bytes(b"%PDF")
    catalogo(
        (2022, "VI Corrida Tecnobit Night Run", "GERAL", "tec_geral.pdf"),
        (2022, "5ª Corrida do Laboratório Cortes Villela", "GERAL", "cv_geral.pdf"),
    ).to_csv(tmp_path / "catalogo.csv", index=False, encoding="utf-8-sig")
    monkeypatch.setattr(mod, "CATALOGO", tmp_path / "catalogo.csv")
    monkeypatch.setattr(mod, "PASTA_PDFS", tmp_path / "raw" / "pdfs")
    monkeypatch.setattr(mod, "ARQ_EXCECOES", tmp_path / "excecoes_catalogo.csv")

    with pytest.raises(SystemExit):
        mod.conferir_provas_do_site({"tec_geral.pdf"})

    (tmp_path / "excecoes_catalogo.csv").write_text(
        "ano;prova_site;motivo\n2022;5ª Corrida do Laboratório Cortes Villela;PDFs de outra prova\n",
        encoding="utf-8")
    mod.conferir_provas_do_site({"tec_geral.pdf"})  # documentada: segue sem parar


# --------------------------------------------------------- curadoria de séries
def test_series_regravadas_com_o_mesmo_separador(tmp_path, monkeypatch):
    """O arquivo é editado no Excel pt-BR (';'). Regravar com ',' fazia o Git mostrar o
    arquivo inteiro como alterado."""
    arq = tmp_path / "series_provas.csv"
    arq.write_text("ano;prova_nome;distancia_km;serie;revisado\n"
                   "2025;8ª CORRIDA UNIMED;6.0;CORRIDA UNIMED;SIM\n", encoding="utf-8-sig")
    monkeypatch.setattr(mod, "ARQ_SERIES", arq)
    dim = pd.DataFrame({"ano": [2025, 2026], "prova_nome": ["8ª CORRIDA UNIMED", "9ª CORRIDA UNIMED"],
                        "distancia_km": [6.0, 6.5]})
    saida = mod.aplicar_series(dim)
    assert list(saida["serie"]) == ["CORRIDA UNIMED", "CORRIDA UNIMED"]
    texto = arq.read_text(encoding="utf-8-sig").splitlines()
    assert texto[0] == "ano;prova_nome;distancia_km;serie;revisado"
    assert texto[-1] == "2026;9ª CORRIDA UNIMED;6.5;CORRIDA UNIMED;NAO"


# --------------------------------------------------------- limpeza
@pytest.mark.parametrize("texto, esperado", [
    ("FAIXA ETÁRIA FEMININA DE 35 A 39 ANOS", (35, 39)),
    ("FAIXA ETÁRIA MASCULINA IGUAL OU SUPERIOR A 80 ANOS", (80, None)),
    ("FAIXA ETÁRIA FEMININA DE 75 ANOS OU MAIS", (75, None)),
    ("FAIXA ETÁRIA MASCULINA DE 65 A 59 ANOS", (65, 69)),  # erro da fonte
])
def test_faixa_etaria(texto, esperado):
    assert mod.faixa_etaria(texto) == esperado


@pytest.mark.parametrize("tempo, esperado", [
    ("32:41.1", ("32:41.1", False)),
    ("1:02::37.8", ("1:02:37.8", True)),
    ("2:08.10.2", ("2:08:10.2", True)),
    ("51:25:3", ("51:25.3", True)),
    ("32441.5", (None, True)),  # ambíguo: não inventa
])
def test_corrigir_tempo(tempo, esperado):
    assert mod.corrigir_tempo(tempo) == esperado
