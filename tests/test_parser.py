"""Testes do parser de PDFs (etapa 02).

Rodar da raiz do repositório:  pytest
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ARQUIVO = Path(__file__).resolve().parents[1] / "pipeline" / "scripts" / "02_parser_pdf.py"

# O nome do arquivo começa com número, então não dá para usar "import 02_parser_pdf".
_spec = importlib.util.spec_from_file_location("parser_pdf", ARQUIVO)
parser = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parser)


# --------------------------------------------------------------- encoding (regressão)
def test_arquivo_em_utf8_sem_bom():
    """Uma versão do parser foi salva com a acentuação corrompida ('º' virou 'Âº').
    O código continuava rodando, mas nenhuma linha de atleta era reconhecida.
    Este teste impede que isso volte a acontecer."""
    bruto = ARQUIVO.read_bytes()
    assert not bruto.startswith(b"\xef\xbb\xbf"), "arquivo salvo com BOM"
    texto = bruto.decode("utf-8")
    for sinal in ("Ã§", "Ã£", "Ã©", "Âº", "Ã­"):
        assert sinal not in texto, f"acentuação corrompida encontrada: {sinal!r}"


@pytest.mark.parametrize("linha", ["1º", "12º", "348º"])
def test_regex_de_posicao_reconhece_ordinal(linha):
    assert parser.RE_POS.match(linha)


def test_regex_de_posicao_rejeita_texto_corrompido():
    assert not parser.RE_POS.match("12Âº")


# ------------------------------------------------------------------ tempo
@pytest.mark.parametrize(
    "tempo, esperado",
    [
        ("32:41.1", 1961.1),
        ("1:02:18.3", 3738.3),
        ("0:59:59", 3599.0),
        ("5:00", 300.0),
    ],
)
def test_tempo_para_segundos(tempo, esperado):
    assert parser.tempo_para_segundos(tempo) == esperado


@pytest.mark.parametrize("tempo", ["", "DNF", "1:02::37", None, 123])
def test_tempo_invalido_vira_none(tempo):
    assert parser.tempo_para_segundos(tempo) is None


# ------------------------------------------------------------------ sexo
@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("GERAL FEMININO", "F"),
        ("FAIXA ETÁRIA MASCULINA DE 35 A 39 ANOS", "M"),
        ("Feminino", "F"),
        ("PCD", None),
        (None, None),
        (float("nan"), None),
    ],
)
def test_sexo_de(texto, esperado):
    assert parser.sexo_de(texto) == esperado


# ------------------------------------------------------------------ validação
def test_validar_aceita_tabela_consistente():
    df = pd.DataFrame(
        {"posicao": [1, 2, 3], "categoria": ["GERAL FEMININO"] * 3, "peito": ["10", "11", "12"]}
    )
    assert parser.validar(df) == []


def test_validar_aponta_posicoes_puladas():
    df = pd.DataFrame(
        {"posicao": [1, 3], "categoria": ["GERAL MASCULINO"] * 2, "peito": ["10", "11"]}
    )
    assert any("não sequenciais" in a for a in parser.validar(df))


def test_validar_aponta_tabela_vazia():
    assert parser.validar(pd.DataFrame()) == ["nenhuma linha extraída"]


def test_validar_ignora_tabela_de_equipes():
    """Os PDFs de PCD trazem, no fim, o ranking de equipes (pontos, sem tempo nem peito).
    Essas linhas geravam alertas falsos em quase todo PDF de PCD e escondiam os verdadeiros."""
    df = pd.DataFrame({
        "posicao": [1, 2, 3, 1],
        "categoria": ["MASCULINO"] * 2 + ["EQUIPES PCD - MASCULINAS"] * 2,
        "tempo": ["30:01.2", "31:15.0", None, None],
        "peito": ["10", "11", None, None],
        "pontos": [None, None, "95", "40"],
    })
    assert parser.validar(df) == []


def test_validar_aponta_atleta_sem_tempo():
    df = pd.DataFrame({
        "posicao": [1, 2], "categoria": ["GERAL MASCULINO"] * 2,
        "tempo": ["30:01.2", None], "peito": ["10", "11"], "pontos": [None, None],
    })
    assert parser.validar(df) == ["1 tempos fora do formato"]


# ------------------------------------------------------------------ blocos
def palavra(texto, x0):
    return {"text": texto, "x0": x0, "x1": x0 + 5 * len(texto)}


def test_blocos_junta_nome_composto():
    linha = [palavra("JUIZ", 100), palavra("DE", 123), palavra("FORA", 136)]
    assert [b["texto"] for b in parser.blocos(linha)] == ["JUIZ DE FORA"]


def test_blocos_separa_tempo_colado_na_equipe():
    """Regressão: uma equipe de nome longo terminava a menos de GAP_BLOCO do tempo e o
    engolia ('...UNIMED JF 27:21.4'), deixando o atleta sem tempo (Bahamas Night Run 2026).
    O tempo também não pode puxar o nº de peito que vem logo depois."""
    linha = [palavra("UNIMED", 300), palavra("JF", 333), palavra("27:21.4", 347), palavra("447", 385)]
    assert [b["texto"] for b in parser.blocos(linha)] == ["UNIMED JF", "27:21.4", "447"]


@pytest.mark.parametrize("tempo", ["27:21.4", "1:02:18.3", "1:02::37.8", "51:25:3"])
def test_palavra_com_cara_de_tempo_fica_sozinha(tempo):
    linha = [palavra("TEAM", 300), palavra(tempo, 323)]
    assert [b["texto"] for b in parser.blocos(linha)] == ["TEAM", tempo]
