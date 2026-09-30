"""
Ranking PJF de Corridas de Rua — Etapa 1: catálogo e download dos PDFs.

Saídas:
  dados/catalogo.csv          -> 1 linha por link "Abrir" (ACUMULATIVO: nada antigo é apagado)
  dados/cabecalhos_brutos.csv -> linhas de cabeçalho (para depurar a heurística)
  dados/raw/pdfs/<ano>/...    -> PDFs originais, nunca alterados
  dados/raw/substituidos/     -> versões antigas de PDFs que a PJF trocou no mesmo link

Checkpoints (o que torna a atualização incremental):
  - PDF que já existe em disco NÃO é baixado de novo.
  - O catálogo novo é UNIDO ao antigo: se a página de um ano falhar, ou um link sumir
    do site, as linhas antigas continuam no catálogo e as provas não somem do banco.
  - PDFs com resultado EXTRAOFICIAL são conferidos de novo a cada execução, porque a PJF
    pode publicar o OFICIAL no mesmo link.

Uso:
  python 01_catalogo_download.py               -> rotina normal
  python 01_catalogo_download.py --verificar   -> confere TODOS os PDFs (correções da PJF)
"""
import argparse
import hashlib
import re
import shutil
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

# Endereço das páginas de resultado. {ano} é trocado por cada ano automaticamente.
# Só altere se a Prefeitura mudar o endereço do site.
URL_ANO = "https://www.pjf.mg.gov.br/secretarias/sel/corridas/ranking_pjf/resultados/{ano}/index.php"
ANO_INICIAL = 2022
ANOS = list(range(ANO_INICIAL, date.today().year + 1))  # de 2022 até o ano atual, sem editar à mão

PASTA_DADOS = Path("dados")
PASTA_RAW = PASTA_DADOS / "raw" / "pdfs"
PASTA_SUBST = PASTA_DADOS / "raw" / "substituidos"
ARQ_CATALOGO = PASTA_DADOS / "catalogo.csv"
INDICE_PARSER = PASTA_DADOS / "processado" / "cache_parser" / "indice.csv"  # escrito pelo 02
PAUSA_SEG = 1.5  # educação com o servidor público: evita bloqueio

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9",
}

# Palavras que indicam cabeçalho de SEÇÃO (tipo de classificação)
PADRAO_SECAO = re.compile(r"faixa|et[aá]ri|geral|pcd|defici|infantil|kids|equipe|premia", re.I)
# Palavras que indicam cabeçalho de PROVA
PADRAO_PROVA = re.compile(r"corrida|prova|etapa|meia|maratona|circuito|\d+\s*[ªº]", re.I)
# Título do ranking do ano (ex.: "38º RANKING PJF ... 2026") — não é prova
PADRAO_RANKING = re.compile(r"ranking", re.I)


def slug(texto, limite: int = 60) -> str:
    """'14ª Corrida de São Pedro' -> '14a_corrida_de_sao_pedro'"""
    if texto is None or pd.isna(texto):  # pandas transforma None em NaN (float)
        texto = ""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "_", t).strip("_").lower()
    return t[:limite] or "sem_nome"


def limpar(texto: str) -> str:
    return " ".join(texto.split()).strip(" •·-")


def md5(caminho: Path) -> str:
    return hashlib.md5(caminho.read_bytes()).hexdigest()


def extrair_catalogo(html: str, ano: int, url_pagina: str):
    """Percorre as linhas da tabela em ordem, carregando o 'contexto'
    (prova e seção atuais) até encontrar uma linha com link 'Abrir'."""
    soup = BeautifulSoup(html, "html.parser")
    registros, cabecalhos = [], []
    prova_atual, secao_atual = None, None
    ordem_prova = 0

    for tr in soup.find_all("tr"):
        link = next(
            (a for a in tr.find_all("a", href=True) if "abrir" in a.get_text(strip=True).lower()),
            None,
        )
        texto = limpar(tr.get_text(" ", strip=True))

        if link:
            rotulo = limpar(re.sub(r"abrir", "", texto, flags=re.I))
            registros.append({
                "ano": ano,
                "ordem_prova": ordem_prova,
                "prova": prova_atual,
                "secao": secao_atual,
                "rotulo": rotulo,               # ex.: "Feminino", "Masculino", "PCDs"
                "url_pdf": urljoin(url_pagina, link["href"]),
            })
            continue

        if not texto or len(texto) > 150:
            # vazio, ou linha "contêiner" de tabela aninhada (junta a página inteira)
            continue

        # Linha sem link = cabeçalho. Classifica pela heurística.
        if PADRAO_SECAO.search(texto) and not PADRAO_PROVA.search(texto):
            tipo = "secao"
            secao_atual = texto
        elif PADRAO_RANKING.search(texto):
            tipo = "ranking"
        elif PADRAO_PROVA.search(texto):
            tipo = "prova"
            prova_atual, secao_atual = texto, None
            ordem_prova += 1
        else:
            tipo = "outro"
        cabecalhos.append({"ano": ano, "tipo_detectado": tipo, "texto": texto})

    return registros, cabecalhos


def nome_arquivo(reg) -> str:
    """Nome ESTÁVEL: ano + prova + hash da URL."""
    h = hashlib.md5(reg["url_pdf"].encode()).hexdigest()[:8]
    return f"{reg['ano']}_{slug(reg['prova'], 40)}_{h}.pdf"


def baixar(sessao: requests.Session, url: str):
    """Devolve (conteúdo, status). Conteúdo é None quando não é PDF."""
    r = sessao.get(url, timeout=60)
    r.raise_for_status()
    time.sleep(PAUSA_SEG)
    if not r.content.startswith(b"%PDF"):
        # O "Abrir" pode levar a uma página HTML intermediária, não ao PDF direto
        return None, f"nao_e_pdf ({r.headers.get('Content-Type')})"
    return r.content, "ok"


def gravar(destino: Path, conteudo: bytes):
    """Grava num arquivo temporário e renomeia: se a execução for interrompida no meio,
    nunca fica um PDF pela metade com cara de PDF completo."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    tmp.write_bytes(conteudo)
    tmp.replace(destino)


def processar_link(sessao, reg, reverificar: bool) -> str:
    if str(reg.url_pdf).rstrip("/").endswith("index.php"):
        return "sem_link_publicado"  # "Abrir" aponta para a própria página
    destino = PASTA_RAW / str(reg.ano) / reg.arquivo

    if destino.exists() and not reverificar:
        return "ja_existia"

    conteudo, status = baixar(sessao, reg.url_pdf)
    if conteudo is None:
        return "ja_existia" if destino.exists() else status

    if not destino.exists():
        gravar(destino, conteudo)
        return "baixado"

    # Reverificação: só troca se o conteúdo mudou, e guarda a versão antiga
    if hashlib.md5(conteudo).hexdigest() == md5(destino):
        return "ja_existia"
    PASTA_SUBST.mkdir(parents=True, exist_ok=True)
    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.move(str(destino), PASTA_SUBST / f"{carimbo}_{destino.name}")
    gravar(destino, conteudo)
    return "atualizado_pela_pjf"


def arquivos_extraoficiais() -> set:
    """PDFs que o parser (etapa 02) leu como EXTRAOFICIAL na última execução."""
    if not INDICE_PARSER.exists():
        return set()
    idx = pd.read_csv(INDICE_PARSER, dtype=str)
    return set(idx.loc[idx["status"].fillna("").str.upper().str.contains("EXTRA"), "arquivo"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verificar", action="store_true",
                    help="confere de novo todos os PDFs já baixados (correções da PJF)")
    args = ap.parse_args()

    PASTA_DADOS.mkdir(exist_ok=True)
    sessao = requests.Session()
    sessao.headers.update(HEADERS)

    # ------------------------------------------------------------ 1. lê o site
    novos, cabecalhos, anos_ok = [], [], []
    for ano in ANOS:
        url = URL_ANO.format(ano=ano)
        try:
            r = sessao.get(url, timeout=30)
            r.raise_for_status()
        except requests.RequestException as e:
            print(f"[{ano}] ERRO ao abrir página: {e} -> mantendo o catálogo antigo deste ano")
            continue
        r.encoding = r.apparent_encoding  # evita acentos quebrados
        regs, cabs = extrair_catalogo(r.text, ano, url)
        print(f"[{ano}] {len(regs)} links 'Abrir' | {len(cabs)} cabeçalhos")
        if regs:
            anos_ok.append(ano)
        novos += regs
        cabecalhos += cabs
        time.sleep(PAUSA_SEG)

    antigo = pd.read_csv(ARQ_CATALOGO, dtype={"ano": int}) if ARQ_CATALOGO.exists() else pd.DataFrame()
    if not novos and antigo.empty:
        raise SystemExit("Nenhum link encontrado e não há catálogo anterior. Verifique a URL e a internet.")
    if not novos:
        print("\nNão foi possível ler o site. O catálogo anterior será usado sem alterações.")

    if cabecalhos:
        pd.DataFrame(cabecalhos).to_csv(PASTA_DADOS / "cabecalhos_brutos.csv",
                                        index=False, encoding="utf-8-sig")

    # ------------------------------------------------------------ 2. une com o catálogo antigo
    novo = pd.DataFrame(novos)
    if not novo.empty:
        novo["arquivo"] = novo.apply(nome_arquivo, axis=1)
        novo["visto_no_site"] = True
        if not antigo.empty:
            # mesmo link já conhecido -> reaproveita o nome de arquivo (evita baixar duplicado
            # quando a PJF muda o texto do cabeçalho, ex.: "Atualizado em ...")
            nome_antigo = antigo.drop_duplicates("url_pdf", keep="last").set_index("url_pdf")["arquivo"]
            conhecidos = novo["url_pdf"].isin(nome_antigo.index)
            novo.loc[conhecidos, "arquivo"] = novo.loc[conhecidos, "url_pdf"].map(nome_antigo)

    if not antigo.empty:
        antigo = antigo.drop(columns=["status_download"], errors="ignore")
        so_no_antigo = antigo[~antigo["url_pdf"].isin(novo.get("url_pdf", pd.Series(dtype=str)))].copy()
        # link que sumiu de uma página lida com sucesso: fica no catálogo, marcado
        so_no_antigo["visto_no_site"] = ~so_no_antigo["ano"].isin(anos_ok) & \
            so_no_antigo.get("visto_no_site", pd.Series(True, index=so_no_antigo.index)).fillna(True).astype(bool)
        catalogo = pd.concat([novo, so_no_antigo], ignore_index=True)
        n_novos = (~novo["url_pdf"].isin(antigo["url_pdf"])).sum() if not novo.empty else 0
    else:
        catalogo = novo
        n_novos = len(novo)
    catalogo = catalogo.sort_values(["ano", "ordem_prova"], kind="stable").reset_index(drop=True)
    print(f"\nCatálogo: {len(catalogo)} links ({n_novos} novos desde a última execução)")
    sumidos = catalogo[~catalogo["visto_no_site"].astype(bool)]
    if len(sumidos):
        print(f"  {len(sumidos)} link(s) não aparecem mais no site (mantidos no catálogo)")

    # ------------------------------------------------------------ 3. download (checkpoint)
    extraoficiais = arquivos_extraoficiais()
    if extraoficiais:
        print(f"  {len(extraoficiais)} PDF(s) EXTRAOFICIAL(is) serão conferidos de novo")

    status = []
    for i, reg in enumerate(catalogo.itertuples(), start=1):
        reverificar = args.verificar or reg.arquivo in extraoficiais
        destino = PASTA_RAW / str(reg.ano) / reg.arquivo
        if reverificar or not destino.exists():
            print(f"[{i}/{len(catalogo)}] {reg.arquivo}", flush=True)
        try:
            status.append(processar_link(sessao, reg, reverificar))
        except requests.RequestException as e:
            status.append("ja_existia" if destino.exists() else f"erro: {e}")
    catalogo["status_download"] = status

    catalogo.to_csv(ARQ_CATALOGO, index=False, encoding="utf-8-sig")
    print("\nResumo do download:")
    print(catalogo["status_download"].value_counts().to_string())
    trocados = catalogo[catalogo["status_download"] == "atualizado_pela_pjf"]
    if len(trocados):
        print("\nPDFs que a PJF substituiu no mesmo link (versão antiga em dados/raw/substituidos):")
        print(trocados[["ano", "prova", "rotulo"]].to_string())


if __name__ == "__main__":
    main()
