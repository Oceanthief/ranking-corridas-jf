"""
Ranking PJF — Etapa 3: limpeza, padronização e carga no DuckDB.

Entrada : dados/processado/resultados_brutos.csv   (saída do 02_parser_pdf.py)
          dados/catalogo.csv                       (saída do 01: conferência site x banco)
Saída   : dados/ranking_pjf.duckdb  com as tabelas
            dim_prova      -> 1 linha por prova (ano + prova + distância)
            fato_resultado -> 1 linha por atleta por prova (Geral + PCD)
          dados/processado/qualidade.csv -> tudo o que foi corrigido, descartado ou precisa de conferência

IDs ESTÁVEIS (dados/ids/): prova_id e resultado_id ficam registrados e são reaproveitados
em toda execução. Prova nova ganha o próximo número; nada antigo é renumerado.

TRAVAS (o script PARA em vez de gravar dados incompletos):
  - prova que já estava no banco e não aparece nos dados novos. Use --permitir-remocao só
    se a remoção for intencional (ex.: a PJF corrigiu o nome da prova);
  - prova listada no site, com o PDF do Geral baixado, que não gerou nenhum resultado. Se
    for erro da fonte (ex.: o link do site leva aos PDFs de outra prova), registre o caso
    em dados/excecoes_catalogo.csv, com o motivo.

BANCO NOVO À PARTE: pelo executar_tudo.py, o banco é montado num arquivo novo
(variável RANKING_BANCO_DESTINO) e só substitui o atual no fim do 04. Se algo falhar no
meio, o banco atual fica intacto. Rodando este script sozinho, ele grava direto no
dados/ranking_pjf.duckdb.

Decisões de modelagem (explicadas em docs/decisoes.md):
  1. GERAL é a base. FAIXA ETÁRIA traz os MESMOS atletas e tempos (99,98% batem),
     só acrescenta a faixa. Então ela vira uma COLUNA, não linhas novas.
  2. PCD é uma classificação separada (atletas não aparecem no Geral) -> entra como linhas.
  3. OFICIAL substitui o EXTRAOFICIAL da mesma prova, classificação e sexo.
  4. Equipes (linhas com pontos e sem tempo) ficam fora nesta fase.

Instalar: pip install duckdb pandas
"""
import io
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

import duckdb
import pandas as pd

PASTA = Path("dados")
ENTRADA = PASTA / "processado" / "resultados_brutos.csv"
CATALOGO = PASTA / "catalogo.csv"
PASTA_PDFS = PASTA / "raw" / "pdfs"
BANCO = PASTA / "ranking_pjf.duckdb"      # banco atual: base das conferências
DESTINO = Path(os.environ.get("RANKING_BANCO_DESTINO") or BANCO)  # onde o banco novo é gravado
PASTA_IDS = PASTA / "ids"
REG_PROVAS = PASTA_IDS / "provas.csv"          # (prova_id, ano, prova_nome, distancia_km)
REG_RESULTADOS = PASTA_IDS / "resultados.csv"  # (resultado_id, chave)
CONTADORES = PASTA_IDS / "contadores.json"     # próximos IDs: nunca reutiliza número
ARQ_SERIES = PASTA / "series_provas.csv"
ARQ_EXCECOES = PASTA / "excecoes_catalogo.csv"  # provas do site sem resultado, com o motivo
PERMITIR_REMOCAO = "--permitir-remocao" in sys.argv
SECOES_ALVO = ("FAIXA", "GERAL", "PCD")  # as mesmas seções que o 02 lê

problemas = []  # log de qualidade: tudo que for corrigido/descartado vem para cá


def registrar(df, motivo, acao):
    if len(df):
        problemas.append(df.assign(motivo=motivo, acao=acao))


# ---------------------------------------------------------------- helpers
def sem_acento(t):
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().upper()


RE_TEMPO_OK = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$")


def corrigir_tempo(t):
    """Corrige erros de digitação da fonte. Devolve (tempo_corrigido, foi_corrigido)."""
    if not isinstance(t, str):
        return None, False
    if RE_TEMPO_OK.match(t):
        return t, False
    novo = t.replace("::", ":")                        # 1:02::37.8 -> 1:02:37.8
    novo = re.sub(r"^(\d+:\d{2})\.(\d{2})\.(\d)$", r"\1:\2.\3", novo)  # 2:08.10.2 -> 2:08:10.2
    novo = re.sub(r"^(\d{2}:\d{2}):(\d)$", r"\1.\2", novo)             # 51:25:3 -> 51:25.3
    return (novo, True) if RE_TEMPO_OK.match(novo) else (None, True)


def segundos(t):
    if not isinstance(t, str):
        return None
    p = [float(x) for x in t.split(":")]
    p = [0.0] * (3 - len(p)) + p
    return round(p[0] * 3600 + p[1] * 60 + p[2], 1)


def faixa_etaria(cat):
    """'FAIXA ETÁRA FEMININA DE 35 A 39 ANOS' -> (35, 39) | 'IGUAL OU SUPERIOR A 80' -> (80, None)"""
    c = sem_acento(cat)
    if m := re.search(r"DE (\d+) A (\d+)", c):
        a, b = int(m.group(1)), int(m.group(2))
        if b < a:              # erro da fonte: "65 A 59" -> 65 a 69
            b = a + 4
        return a, b
    if m := re.search(r"(\d+)\s*(ANOS)? OU MAIS|(?:SUPERIOR|MAIOR)[^\d]*(\d+)", c):
        return int(m.group(1) or m.group(3)), None
    return None, None


def tipo_resultado(t):
    t = sem_acento(t)
    if t.startswith("GERAL"):
        return "GERAL"
    if t.startswith("FAIXA"):
        return "FAIXA"
    if "PCD" in t or "DEFICIENCIA" in t:
        return "PCD"
    return "OUTRO"


def sexo(cat, tipo_pdf):
    for t in (sem_acento(cat), sem_acento(tipo_pdf)):
        if "FEMININ" in t:
            return "F"
        if "MASCULIN" in t:
            return "M"
    return None


def ler_curadoria(arq: Path):
    """Lê um CSV editado à mão (às vezes no Excel pt-BR: ';' e acentos em latin-1).
    Devolve também o separador, para regravar no mesmo formato e o diff no Git
    mostrar só as linhas que mudaram."""
    try:
        texto = arq.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        texto = arq.read_text(encoding="latin-1")
    primeira = texto.splitlines()[0] if texto else ""
    sep = ";" if primeira.count(";") >= primeira.count(",") else ","
    return pd.read_csv(io.StringIO(texto), sep=sep, dtype=str), sep


# ---------------------------------------------------------------- oficial x extraoficial
def descartar_extraoficiais(df):
    """OFICIAL substitui o EXTRAOFICIAL da mesma prova, classificação e SEXO.
    Por sexo porque a PJF pode homologar o feminino antes do masculino: até sair o oficial
    do masculino, o extraoficial dele continua valendo. Linhas sem sexo identificado
    (PDF de PCD sem divisão por sexo) seguem a regra da classificação inteira.
    Devolve (mantidas, descartadas)."""
    eh_oficial = df.assign(_of=df["pdf_status"].eq("OFICIAL"))
    prova_tipo = ["ano", "prova_nome", "distancia_km", "tipo"]
    por_sexo = eh_oficial.groupby(prova_tipo + ["sexo"], dropna=False)["_of"].transform("any")
    por_tipo = eh_oficial.groupby(prova_tipo, dropna=False)["_of"].transform("any")
    tem_oficial = por_sexo.where(df["sexo"].notna(), por_tipo).astype(bool)
    descartar = df["pdf_status"].ne("OFICIAL") & tem_oficial
    return df[~descartar].copy(), df[descartar]


def status_da_prova(status):
    """A prova só é OFICIAL quando todas as suas listas são oficiais."""
    return "OFICIAL" if status.eq("OFICIAL").all() else "EXTRAOFICIAL"


# ---------------------------------------------------------------- site x banco
# Palavras que não distinguem uma prova de outra (várias têm "NIGHT RUN", "SOLIDÁRIA"...)
GENERICAS = {"CORRIDA", "PROVA", "RUA", "RUSTICA", "SOLIDARIA", "CAMINHADA", "NIGHT", "RUN",
             "JUIZ", "FORA", "RESULTADO", "EXTRA", "OFICIAL", "DOS", "DAS"}


def chave_titulo(texto):
    """'10ª Corrida ... - Atualizado em 19/09/2022' -> '10A CORRIDA ...' (sem a atualização)"""
    return re.sub(r"\s*-?\s*ATUALIZADO\b.*$", "", sem_acento(texto)).strip()


def palavras_chave(texto):
    return {p for p in re.findall(r"[A-Z]{3,}", chave_titulo(texto)) if p not in GENERICAS}


def titulo_confere(titulo_site, titulo_pdf):
    """O título dentro do PDF é da prova anunciada no site? Sem palavras que distingam a
    prova, considera que sim: o objetivo é pegar o PDF trocado, não criar alarme falso."""
    a, b = palavras_chave(titulo_site), palavras_chave(titulo_pdf)
    return not a or not b or bool(a & b)


def filtrar(df, condicoes):
    """df filtrado por uma lista de booleanos (funciona também com df vazio)."""
    return df[pd.Series(list(condicoes), index=df.index, dtype=bool)]


def pdfs_com_titulo_trocado(df):
    """Um registro por PDF cujo título interno não bate com o cabeçalho do site."""
    pdfs = df.drop_duplicates("arquivo")[["ano", "prova_site", "pdf_prova", "arquivo"]]
    return filtrar(pdfs, (not titulo_confere(s, p) for s, p in
                          zip(pdfs["prova_site"].fillna(""), pdfs["pdf_prova"].fillna(""))))


def provas_do_site_sem_resultado(catalogo, arquivos_no_banco, arquivos_em_disco):
    """Cabeçalhos de prova do site que têm PDF do Geral baixado, mas nenhum resultado entre
    os arquivos que chegaram ao banco. Devolve (ano, prova_site, chave), um por prova."""
    cat = catalogo.assign(secao=catalogo["secao"].fillna("").str.upper())
    cat = cat[cat["secao"].str.contains("|".join(SECOES_ALVO))].copy()
    cat["chave"] = cat["prova"].fillna("").map(chave_titulo)
    no_banco = set(zip(cat.loc[cat["arquivo"].isin(arquivos_no_banco), "ano"],
                       cat.loc[cat["arquivo"].isin(arquivos_no_banco), "chave"]))
    geral = cat[cat["secao"].str.contains("GERAL") & cat["arquivo"].isin(arquivos_em_disco)]
    faltando = filtrar(geral, (k not in no_banco for k in zip(geral["ano"], geral["chave"])))
    return (faltando.drop_duplicates(["ano", "chave"])
            .rename(columns={"prova": "prova_site"})[["ano", "prova_site", "chave"]]
            .reset_index(drop=True))


def ler_excecoes():
    if not ARQ_EXCECOES.exists():
        return pd.DataFrame(columns=["ano", "prova_site", "motivo", "chave"])
    ex, _ = ler_curadoria(ARQ_EXCECOES)
    ex["ano"] = ex["ano"].astype(int)
    ex["chave"] = ex["prova_site"].map(chave_titulo)
    return ex


def registrar_pdfs_trocados(df):
    trocados = pdfs_com_titulo_trocado(df)
    if len(trocados):
        print(f"\n⚠ {len(trocados)} PDF(s) com o título de outra prova (o link do site leva ao PDF errado):")
        print(trocados[["ano", "prova_site", "pdf_prova", "arquivo"]].to_string(index=False))
        problemas.append(trocados.assign(motivo="PDF com título de outra prova", acao="conferir",
                                         atleta=None, tempo=None))


def conferir_provas_do_site(arquivos_no_banco):
    """TRAVA: toda prova do site com PDF do Geral baixado precisa gerar resultados, ou estar
    documentada em excecoes_catalogo.csv. Sem isso, uma prova inteira sumia em silêncio."""
    if not CATALOGO.exists():
        print(f"Aviso: {CATALOGO} não encontrado, conferência site x banco pulada.")
        return
    catalogo = pd.read_csv(CATALOGO, encoding="utf-8-sig")
    em_disco = {f.name for f in PASTA_PDFS.rglob("*.pdf")}
    faltando = provas_do_site_sem_resultado(catalogo, arquivos_no_banco, em_disco)
    ex = ler_excecoes()
    chaves_ex = set(zip(ex["ano"], ex["chave"]))
    chaves_faltando = set(zip(faltando["ano"], faltando["chave"]))
    novas = filtrar(faltando, (k not in chaves_ex for k in zip(faltando["ano"], faltando["chave"])))
    obsoletas = filtrar(ex, (k not in chaves_faltando for k in zip(ex["ano"], ex["chave"])))

    if n := len(faltando) - len(novas):
        print(f"Provas do site sem resultado, documentadas em {ARQ_EXCECOES.name}: {n}")
    if len(obsoletas):
        print(f"Aviso: {len(obsoletas)} exceção(ões) em {ARQ_EXCECOES.name} não são mais necessárias "
              f"(a prova agora tem resultados). Pode apagar:")
        print(obsoletas[["ano", "prova_site"]].to_string(index=False))
    if len(novas):
        print(f"\n⚠ {len(novas)} prova(s) do site com o PDF do Geral baixado, mas SEM nenhum resultado:")
        print(novas[["ano", "prova_site"]].to_string(index=False))
        raise SystemExit(
            "\nParado para nenhuma prova sumir em silêncio. Confira os PDFs dessa prova (o aviso de "
            "'título de outra prova', se houver, costuma explicar).\nSe for erro da fonte, registre "
            f"em {ARQ_EXCECOES} uma linha com: ano;prova_site;motivo")


# ---------------------------------------------------------------- séries de provas
# Casos que a regra automática não resolve: decisão humana, registrada no código
AJUSTES_SERIE = {
    "BAHAMAS NIGHT RUN": "CORRIDA BAHAMAS NIGHT RUN",
    "TECNOBIT NIGHT RUN": "CORRIDA TECNOBIT",
    "CORRIDA TECNOBIT NIGHT RUN": "CORRIDA TECNOBIT",
    "CORRIDA TECNOBIT INFORMATICA": "CORRIDA TECNOBIT",
    "CORRIDA SOLIDARIA OUTUBRO ROSA ASCOMCER": "CORRIDA SOLIDARIA DA ASCOMCER",
    "CORRIDA ANOS DO INDEPENDENCIA SHOPPING": "CORRIDA INDEPENDENCIA SHOPPING",
    "MEIA MARATONA DE": "MEIA MARATONA DE JUIZ DE FORA",
}


def sugerir_serie(nome):
    """'10ª CORRIDA RÚSTICA DO RODOVIÁRIO...' -> 'CORRIDA RODOVIARIO CAMILO DOS SANTOS'"""
    t = sem_acento(nome)
    t = re.sub(r"\b\d+\s*[AO]?\b|\b[IVX]+\b|\b20\d\d\b", "", t)  # edição e ano
    t = re.sub(r"NIGHT RUN 5K - |- 5K", "", t)
    for a, b in [("VILELLA", "VILLELA"), ("INFORMATICA ", ""), ("DE RUA ", ""),
                 ("RUSTICA ", ""), ("CORRIDA E CAMINHADA", "CORRIDA"), ("CORRIDA DA ", "CORRIDA "),
                 ("CORRIDA DO ", "CORRIDA "), ("CORRIDA DE ", "CORRIDA "), (" JUIZ DE FORA", "")]:
        t = t.replace(a, b)
    t = " ".join(re.sub(r"[^A-Z ]", " ", t).split())
    return AJUSTES_SERIE.get(t, t)


def aplicar_series(dim):
    """Lê o de-para revisado por você. Provas novas entram com sugestão e aviso."""
    chave = ["ano", "prova_nome", "distancia_km"]
    sep = ";"
    if ARQ_SERIES.exists():
        mapa, sep = ler_curadoria(ARQ_SERIES)
        mapa["ano"] = mapa["ano"].astype(int)
        mapa["distancia_km"] = mapa["distancia_km"].str.replace(",", ".").astype(float)
        mapa["prova_nome"] = mapa["prova_nome"].str.strip()
        mapa = mapa.drop_duplicates(chave, keep="last")  # linha repetida duplicaria a prova
    else:
        mapa = pd.DataFrame(columns=chave + ["serie", "revisado"])
    dim = dim.merge(mapa[chave + ["serie"]], on=chave, how="left")
    novas = dim["serie"].isna()
    if novas.any():
        dim.loc[novas, "serie"] = dim.loc[novas, "prova_nome"].map(sugerir_serie)
        novo_mapa = pd.concat([
            mapa,
            dim.loc[novas, chave + ["serie"]].assign(revisado="NAO"),
        ])
        novo_mapa.to_csv(ARQ_SERIES, index=False, sep=sep, encoding="utf-8-sig")
        print(f"ATENÇÃO: {novas.sum()} prova(s) nova(s) com série sugerida automaticamente:")
        print(dim.loc[novas, ["ano", "prova_nome", "distancia_km", "serie"]].to_string(index=False))
        print(f"Revise {ARQ_SERIES} e marque revisado=SIM.")
    elif "revisado" in mapa and (pend := mapa["revisado"].fillna("").str.upper().ne("SIM").sum()):
        print(f"Lembrete: {pend} prova(s) ainda com revisado=NAO em {ARQ_SERIES}.")
    return dim


# ---------------------------------------------------------------- IDs estáveis
def ler_contadores():
    return json.loads(CONTADORES.read_text()) if CONTADORES.exists() else {}


def salvar_contadores(c):
    PASTA_IDS.mkdir(parents=True, exist_ok=True)
    CONTADORES.write_text(json.dumps(c, indent=2))


def txt(serie):
    """Normaliza para texto comparável (números sem '.0', nulos como '')."""
    num = pd.to_numeric(serie, errors="coerce")
    if num.notna().sum() == serie.notna().sum() and serie.notna().any():
        return num.round(3).map(lambda v: "" if pd.isna(v) else (str(int(v)) if float(v).is_integer() else str(v)))
    return serie.astype("string").fillna("").str.strip()


def chave_resultado(f):
    """Chave natural de um resultado: prova + classificação + sexo + posição + peito + nome."""
    k = (txt(f["prova_id"]) + "|" + f["classificacao"].astype(str) + "|" + txt(f["sexo"]) + "|"
         + txt(f["posicao_geral"]) + "|" + txt(f["peito"]) + "|" + txt(f["atleta_norm"]))
    # desempate raro: mesma chave repetida recebe sufixo #2, #3...
    n = k.groupby(k).cumcount()
    return k.where(n == 0, k + "#" + (n + 1).astype(str))


def semear_do_banco():
    """1ª execução com IDs estáveis: copia os IDs do banco atual, para não mudar nada
    do que já foi publicado (Excel, Kaggle, relatório)."""
    if REG_PROVAS.exists() or not BANCO.exists():
        return
    with duckdb.connect(str(BANCO), read_only=True) as con:
        tabelas = {t[0] for t in con.sql("SHOW TABLES").fetchall()}
        if not {"dim_prova", "fato_resultado"} <= tabelas:
            return
        p = con.sql("SELECT prova_id, ano, prova_nome, distancia_km FROM dim_prova").df()
        f = con.sql("SELECT resultado_id, prova_id, classificacao, sexo, posicao_geral, peito, "
                    "atleta_norm FROM fato_resultado").df()
    PASTA_IDS.mkdir(parents=True, exist_ok=True)
    p.to_csv(REG_PROVAS, index=False, encoding="utf-8-sig")
    pd.DataFrame({"resultado_id": f["resultado_id"], "chave": chave_resultado(f)}).to_csv(
        REG_RESULTADOS, index=False, encoding="utf-8-sig")
    c = ler_contadores()
    c["proximo_prova_id"] = int(p["prova_id"].max()) + 1
    c["proximo_resultado_id"] = int(f["resultado_id"].max()) + 1
    salvar_contadores(c)
    print(f"IDs atuais registrados a partir do banco: {len(p)} provas, {len(f):,} resultados.")


def ids_provas(dim):
    """Aplica o registro de provas. Devolve dim com prova_id estável."""
    chave = ["ano", "prova_nome", "distancia_km"]
    reg = (pd.read_csv(REG_PROVAS, dtype={"prova_nome": str}, encoding="utf-8-sig")
           if REG_PROVAS.exists() else pd.DataFrame(columns=["prova_id"] + chave))
    reg["ano"] = reg["ano"].astype(int)
    reg["distancia_km"] = reg["distancia_km"].astype(float)

    # TRAVA: prova registrada que sumiu dos dados
    faltando = reg.merge(dim[chave], on=chave, how="left", indicator=True)
    faltando = faltando[faltando["_merge"] == "left_only"]
    if len(faltando):
        print(f"\n⚠ {len(faltando)} prova(s) que já estavam no banco NÃO aparecem nos dados novos:")
        print(faltando[["prova_id"] + chave].to_string(index=False))
        if not PERMITIR_REMOCAO:
            raise SystemExit(
                "\nParado para não apagar dados. Causas comuns: PDF não baixado/lido, ou a PJF "
                "mudou o nome da prova.\nSe a remoção for intencional, rode de novo com "
                "--permitir-remocao.")
        print("--permitir-remocao: essas provas serão retiradas do banco (IDs não serão reutilizados).")

    dim = dim.merge(reg[["prova_id"] + chave], on=chave, how="left")
    novas = dim["prova_id"].isna()
    c = ler_contadores()
    prox = max(int(c.get("proximo_prova_id", 1)), int(reg["prova_id"].max()) + 1 if len(reg) else 1)
    dim.loc[novas, "prova_id"] = range(prox, prox + novas.sum())
    dim["prova_id"] = dim["prova_id"].astype(int)
    if novas.any():
        print(f"{novas.sum()} prova(s) nova(s) registrada(s) com IDs {prox}–{prox + novas.sum() - 1}.")
    c["proximo_prova_id"] = prox + int(novas.sum())
    salvar_contadores(c)
    reg_novo = pd.concat([reg[~reg["prova_id"].isin(faltando["prova_id"])] if PERMITIR_REMOCAO else reg,
                          dim.loc[novas, ["prova_id"] + chave]])
    reg_novo.to_csv(REG_PROVAS, index=False, encoding="utf-8-sig")
    return dim.sort_values(["data", "distancia_km"]).reset_index(drop=True)


def ids_resultados(fato):
    reg = (pd.read_csv(REG_RESULTADOS, dtype={"chave": str}, encoding="utf-8-sig")
           if REG_RESULTADOS.exists() else pd.DataFrame(columns=["resultado_id", "chave"]))
    fato = fato.copy()
    fato["chave"] = chave_resultado(fato)
    fato = fato.merge(reg, on="chave", how="left")
    novos = fato["resultado_id"].isna()
    c = ler_contadores()
    prox = max(int(c.get("proximo_resultado_id", 1)), int(reg["resultado_id"].max()) + 1 if len(reg) else 1)
    fato.loc[novos, "resultado_id"] = range(prox, prox + novos.sum())
    fato["resultado_id"] = fato["resultado_id"].astype(int)
    c["proximo_resultado_id"] = prox + int(novos.sum())
    salvar_contadores(c)
    # registro acumula: chave antiga que sumiu (ex.: extraoficial trocado pelo oficial)
    # continua registrada e seu número nunca é reutilizado
    pd.concat([reg, fato.loc[novos, ["resultado_id", "chave"]]]).to_csv(
        REG_RESULTADOS, index=False, encoding="utf-8-sig")
    print(f"Resultados: {(~novos).sum():,} com ID mantido | {novos.sum():,} novos")
    return fato.drop(columns="chave")


# ---------------------------------------------------------------- execução
def main():
    # ------------------------------------------------------------ 1. carga
    df = pd.read_csv(ENTRADA, dtype=str, encoding="utf-8-sig")
    df["ano"] = df["ano"].astype(int)
    print(f"Linhas brutas: {len(df):,}")

    # ------------------------------------------------------------ 2. só resultados individuais
    eh_equipe = df["pontos"].notna() & df["tempo"].isna()
    registrar(df[eh_equipe], "ranking de equipes", "fora do escopo")
    df = df[~eh_equipe].copy()

    df["tipo"] = df["pdf_tipo_resultado"].map(tipo_resultado)
    df["distancia_km"] = df["pdf_distancia_km"].astype(float)
    df["prova_nome"] = df["pdf_prova"].str.strip().str.upper()
    # o sexo vem antes do passo 3: a troca extraoficial -> oficial é feita por sexo
    df["sexo"] = [sexo(c, t) for c, t in zip(df["categoria"], df["pdf_tipo_resultado"])]

    # ------------------------------------------------------------ 2b. o PDF é da prova do site?
    registrar_pdfs_trocados(df)

    # ------------------------------------------------------------ 3. OFICIAL vence EXTRAOFICIAL
    chave_prova = ["ano", "prova_nome", "distancia_km"]
    df, descartados = descartar_extraoficiais(df)
    registrar(descartados, "extraoficial com versão oficial publicada", "descartado")

    # ------------------------------------------------------------ 3b. nenhuma prova some em silêncio
    conferir_provas_do_site(set(df.loc[df["tipo"].isin(["GERAL", "PCD"]), "arquivo"]))

    # ------------------------------------------------------------ 4. limpeza de campos
    registrar(df[df["sexo"].isna()], "sexo não identificado no PDF", "mantido com sexo nulo")
    registrar(df[df["tempo"].isna()], "tempo ausente no PDF", "tempo nulo")
    corr = df["tempo"].map(corrigir_tempo)
    df["tempo"] = corr.str[0]
    foi = corr.str[1].astype(bool)
    registrar(df[foi & df["tempo"].notna()], "tempo com erro de digitação", "corrigido")
    registrar(df[foi & df["tempo"].isna()], "tempo irrecuperável", "tempo nulo")
    df["tempo_seg"] = df["tempo"].map(segundos)

    for col in ("atleta", "cidade", "equipe"):
        df[col] = df[col].str.strip().replace({"-": None, "": None})
    df["atleta_norm"] = df["atleta"].map(sem_acento)  # base para o cruzamento de atletas
    df["peito"] = pd.to_numeric(df["peito"], errors="coerce").astype("Int64")
    df["posicao"] = pd.to_numeric(df["posicao"], errors="coerce").astype("Int64")

    # ------------------------------------------------------------ 5. dim_prova
    df["data"] = pd.to_datetime(df["pdf_data"], format="%d/%m/%Y", errors="coerce")
    dim_prova = (
        df.groupby(chave_prova, as_index=False)
        .agg(data=("data", "min"), edicao_ranking=("pdf_ranking", lambda s: int(float(s.iloc[0]))),
             status=("pdf_status", status_da_prova))
        .sort_values(["data", "distancia_km"])
        .reset_index(drop=True)
    )
    semear_do_banco()
    dim_prova = ids_provas(dim_prova)
    dim_prova = aplicar_series(dim_prova)
    dim_prova = dim_prova[["prova_id"] + [c for c in dim_prova.columns if c != "prova_id"]]
    df = df.merge(dim_prova[["prova_id"] + chave_prova], on=chave_prova)

    # ------------------------------------------------------------ 6. Geral + Faixa -> uma linha
    chave_atleta = ["prova_id", "sexo", "peito", "atleta_norm"]
    geral = df[df["tipo"] == "GERAL"]
    faixa = df[df["tipo"] == "FAIXA"].copy()
    faixa[["faixa_min", "faixa_max"]] = faixa["categoria"].map(faixa_etaria).tolist()
    faixa = faixa.rename(columns={"posicao": "posicao_faixa", "categoria": "faixa_original"})
    faixa = faixa.drop_duplicates(chave_atleta)

    fato_geral = geral.merge(
        faixa[chave_atleta + ["faixa_min", "faixa_max", "faixa_original", "posicao_faixa"]],
        on=chave_atleta, how="left", indicator=True,
    )
    registrar(fato_geral[fato_geral["_merge"] == "left_only"],
              "atleta do Geral sem faixa etária correspondente", "mantido sem faixa")
    fato_geral = fato_geral.drop(columns="_merge").rename(columns={"posicao": "posicao_geral"})

    pcd = df[df["tipo"] == "PCD"].rename(columns={"posicao": "posicao_geral"})
    fato = pd.concat([fato_geral.assign(classificacao="GERAL"), pcd.assign(classificacao="PCD")])

    dup = fato.duplicated(["prova_id", "classificacao", "sexo", "peito", "atleta_norm"])
    registrar(fato[dup], "linha duplicada", "descartado")
    fato = fato[~dup]

    colunas = ["prova_id", "classificacao", "sexo", "posicao_geral", "atleta", "atleta_norm",
               "cidade", "equipe", "peito", "tempo", "tempo_seg", "faixa_min", "faixa_max",
               "posicao_faixa", "faixa_original", "arquivo"]
    fato = fato[colunas].reset_index(drop=True)
    fato = ids_resultados(fato)
    fato = fato[["resultado_id"] + colunas].sort_values("resultado_id").reset_index(drop=True)

    # ------------------------------------------------------------ 6b. conferência com o banco atual
    if BANCO.exists():
        with duckdb.connect(str(BANCO), read_only=True) as con:
            if "fato_resultado" in {t[0] for t in con.sql("SHOW TABLES").fetchall()}:
                antes = con.sql("SELECT prova_id, count(*) n FROM fato_resultado GROUP BY 1").df()
                depois = fato.groupby("prova_id").size().rename("n_novo").reset_index()
                cmp = antes.merge(depois, on="prova_id", how="left").fillna({"n_novo": 0})
                caiu = cmp[cmp["n_novo"] < cmp["n"] * 0.98]
                if len(caiu):
                    print("\n⚠ Provas com MENOS resultados que no banco anterior (confira os PDFs):")
                    print(caiu.merge(dim_prova[["prova_id", "prova_nome"]], on="prova_id").to_string(index=False))

    # ------------------------------------------------------------ 7. grava
    if DESTINO != BANCO:
        # banco novo à parte: começa de um arquivo vazio (o DuckDB não devolve o espaço das
        # tabelas substituídas, e o arquivo só crescia a cada atualização)
        for arq in (DESTINO, Path(f"{DESTINO}.wal")):
            arq.unlink(missing_ok=True)
    with duckdb.connect(str(DESTINO)) as con:
        # register() com nomes distintos: evita o DuckDB ler a tabela antiga do banco
        # em vez do DataFrame quando os nomes coincidem
        con.register("df_dim_prova", dim_prova)
        con.register("df_fato", fato)
        con.execute("CREATE OR REPLACE TABLE dim_prova AS SELECT * FROM df_dim_prova")
        con.execute("CREATE OR REPLACE TABLE fato_resultado AS SELECT * FROM df_fato")
        con.execute("""
            CREATE OR REPLACE VIEW vw_resultados AS
            SELECT p.ano, p.data, p.serie, p.prova_nome, p.distancia_km, p.status,
                   f.* EXCLUDE (arquivo),
                   -- pace em SEGUNDOS por km: número para cálculo (média, ranking, gráfico).
                   -- Nunca em minutos decimais: 5.28 min/km parece 5'28" mas é 5'17".
                   ROUND(f.tempo_seg / p.distancia_km, 1) AS pace_seg_km,
                   -- texto m:ss só para leitura humana
                   printf('%d:%02d', (f.tempo_seg / p.distancia_km)::INT // 60,
                                     (f.tempo_seg / p.distancia_km)::INT % 60) AS pace_mmss,
                   -- mais rápido que ~2:37/km (recorde mundial dos 10 km) = erro na fonte
                   (f.tempo_seg / p.distancia_km) < 150 AS pace_suspeito
            FROM fato_resultado f JOIN dim_prova p USING (prova_id)
        """)

    qual = pd.concat(problemas, ignore_index=True) if problemas else pd.DataFrame()
    if not qual.empty:
        qual[["motivo", "acao", "ano", "pdf_prova", "atleta", "tempo", "arquivo"]].to_csv(
            PASTA / "processado" / "qualidade.csv", index=False, encoding="utf-8-sig")

    print(f"\nProvas: {len(dim_prova)} | Resultados: {len(fato):,}")
    print(fato.groupby("classificacao").size().to_string())
    print("\nLog de qualidade:")
    print(qual.groupby(["motivo", "acao"]).size().to_string() if not qual.empty else "vazio")


if __name__ == "__main__":
    main()
