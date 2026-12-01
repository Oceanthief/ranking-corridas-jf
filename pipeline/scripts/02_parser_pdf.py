"""
Ranking PJF — Etapa 2: parser dos PDFs de resultado.

Ideia central: o texto corrido do PDF junta as colunas ("SÃO JOÃO NEPOMUCENO NATIVOS"),
então usamos a POSIÇÃO HORIZONTAL de cada palavra:
  1. palavras da mesma linha são agrupadas pela altura (top);
  2. palavras vizinhas com espaço pequeno entre si formam um "bloco" (ex.: "JUIZ DE FORA");
  3. cada bloco vai para a coluna cujo cabeçalho (ATLETA, CIDADE...) está mais perto.

Checkpoint: cada PDF lido é guardado em dados/processado/cache_parser/. Na próxima
execução, só são lidos os PDFs NOVOS ou ALTERADOS (conferidos pelo hash do arquivo).
Se você mudar a lógica do parser, aumente PARSER_VERSAO: aí todos são relidos.

Uso:  python 02_parser_pdf.py             -> processa dados/catalogo.csv (usa o cache)
      python 02_parser_pdf.py --reler     -> ignora o cache e relê todos os PDFs
      python 02_parser_pdf.py arquivo.pdf -> testa um PDF só
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd
import pdfplumber

PARSER_VERSAO = "2026-12-01"  # mude ao alterar o parser: invalida o cache e relê tudo

GAP_BLOCO = 8          # pontos: espaço entre palavras maior que isso = outro bloco
TOL_LINHA = 3          # pontos: palavras com 'top' tão próximo estão na mesma linha

RE_POS = re.compile(r"^(\d+)º$")
RE_TEMPO = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$")
# Palavra com cara de tempo, mesmo com erro de digitação ("27:21.4", "1:02::37.8", "51:25:3")
RE_PARECE_TEMPO = re.compile(r"^\d{1,2}:\d{2}[\d:.]*$")
RE_TITULO = re.compile(r"RESULTADO\s+(?P<status>[\w\s]+?)\s+-\s+(?P<tipo>.+?)\s+-\s+(?P<dist>[\d.,]+)\s*KM", re.I)
RE_DATA = re.compile(r"^\d{2}/\d{2}/\d{4}$")
RE_RANKING = re.compile(r"(\d+)º\s+RANKING", re.I)
COLUNAS = ["COL", "ATLETA", "CIDADE", "EQUIPE", "TEMPO", "PEITO", "PONTOS", "TOTAL"]


def agrupar_linhas(palavras):
    linhas = []
    for w in sorted(palavras, key=lambda w: (round(w["top"]), w["x0"])):
        if linhas and abs(linhas[-1][0]["top"] - w["top"]) <= TOL_LINHA:
            linhas[-1].append(w)
        else:
            linhas.append([w])
    return [sorted(l, key=lambda w: w["x0"]) for l in linhas]


def blocos(linha):
    """Junta palavras vizinhas em blocos ("JUIZ DE FORA"). Um tempo é sempre um bloco
    próprio: quando o nome da equipe é longo, ele termina a menos de GAP_BLOCO do tempo,
    e o tempo era engolido pela equipe ("...UNIMED JF 27:21.4"), deixando o atleta sem tempo."""
    out = []
    for w in linha:
        isolado = bool(RE_PARECE_TEMPO.match(w["text"]))
        if out and not isolado and not out[-1]["isolado"] and w["x0"] - out[-1]["x1"] <= GAP_BLOCO:
            out[-1]["texto"] += " " + w["text"]
            out[-1]["x1"] = w["x1"]
        else:
            out.append({"texto": w["text"], "x0": w["x0"], "x1": w["x1"], "isolado": isolado})
    return out


def centro(b):
    return (b["x0"] + b["x1"]) / 2


def mapa_colunas(linha):
    """Recebe a linha de cabeçalho e devolve {coluna: x_centro}."""
    mapa = {}
    for w in linha:
        t = w["text"].upper()
        if t == "Nº":
            continue
        if t in COLUNAS:
            mapa[t] = (w["x0"] + w["x1"]) / 2
    return mapa


def parse_pdf(caminho: Path) -> tuple[pd.DataFrame, dict]:
    meta, registros = {}, []
    categoria, colunas = None, None

    with pdfplumber.open(caminho) as pdf:
        for n_pag, pagina in enumerate(pdf.pages, start=1):
            palavras = pagina.dedupe_chars().extract_words()
            em_cabecalho = True  # topo de cada página: ranking / prova / data / título
            for linha in agrupar_linhas(palavras):
                texto = " ".join(w["text"] for w in linha)
                primeira = linha[0]["text"]

                # --- Cabeçalho da página (se repete em todas; os dados são lidos só na 1ª)
                if em_cabecalho:
                    if (m := RE_TITULO.search(texto)):
                        meta.setdefault("status", m.group("status").strip().upper())
                        meta.setdefault("tipo_resultado", m.group("tipo").strip().upper())
                        meta.setdefault("distancia_km", float(m.group("dist").replace(",", ".")))
                        em_cabecalho = False
                    elif (m := RE_RANKING.search(texto)):
                        meta.setdefault("ranking", int(m.group(1)))
                    elif RE_DATA.match(texto):
                        meta.setdefault("data", texto)
                    elif "ranking" in meta:
                        meta.setdefault("prova", texto)
                    continue

                # --- Linha de colunas
                if primeira.upper() == "COL":
                    colunas = mapa_colunas(linha)
                    continue

                # --- Linha de atleta: começa com "12º"
                if (m := RE_POS.match(primeira)) and colunas:
                    reg = {"posicao": int(m.group(1)), "categoria": categoria, "pagina": n_pag}
                    for b in blocos(linha[1:]):
                        col = min(colunas, key=lambda c: abs(colunas[c] - centro(b)))
                        # ATLETA é alinhado à esquerda: o centro do bloco fica longe do
                        # centro do cabeçalho, então usamos a borda esquerda para ele
                        if b["x0"] < colunas.get("ATLETA", 0):
                            col = "ATLETA"
                        reg[col.lower()] = (reg.get(col.lower(), "") + " " + b["texto"]).strip()
                    registros.append(reg)
                    continue

                # --- Faixa de categoria ("FAIXA ETÁRIA FEMININA DE 16 A 17 ANOS", "GERAL FEMININO"...)
                if not re.match(r"^(Página|\d+ª COLOCADA)", texto, re.I) and texto.isupper():
                    categoria = texto

    df = pd.DataFrame(registros)
    return df, meta


def validar(df: pd.DataFrame) -> list[str]:
    """Checagens que pegam erro de parsing sem precisar olhar o PDF."""
    alertas = []
    if df.empty:
        return ["nenhuma linha extraída"]
    # Tabelas de equipes dentro dos PDFs de PCD (têm pontos, mas não têm tempo) ficam fora
    # das checagens: elas são descartadas no 03 e só geravam alertas falsos, que escondiam
    # os verdadeiros.
    if "pontos" in df:
        sem_tempo = df["tempo"].isna() if "tempo" in df else True
        df = df[~(df["pontos"].notna() & sem_tempo)]
        if df.empty:
            return []
    if "tempo" in df and (inval := (~df["tempo"].fillna("").str.match(RE_TEMPO.pattern))).any():
        alertas.append(f"{inval.sum()} tempos fora do formato")
    if "peito" in df and (~df["peito"].fillna("").str.fullmatch(r"\d+")).any():
        alertas.append("nº de peito não numérico")
    for cat, g in df.groupby("categoria", dropna=False):
        esperado = list(range(1, len(g) + 1))
        if g["posicao"].tolist() != esperado and "COLOCADA" not in str(cat):
            alertas.append(f"posições não sequenciais em '{cat}'")
    return alertas


def tempo_para_segundos(t: str):
    """'1:02:18.3' -> 3738.3 | '32:41.1' -> 1961.1"""
    if not isinstance(t, str) or not RE_TEMPO.match(t):
        return None
    partes = [float(x) for x in t.split(":")]
    while len(partes) < 3:
        partes.insert(0, 0.0)
    h, m, s = partes
    return round(h * 3600 + m * 60 + s, 1)


def sexo_de(texto: str):
    t = "" if pd.isna(texto) else str(texto).upper()
    if "FEMININ" in t:
        return "F"
    if "MASCULIN" in t:
        return "M"
    return None


SECOES_ALVO = ("FAIXA", "GERAL", "PCD")  # o que entra no banco nesta fase

PASTA = Path("dados")
CACHE = PASTA / "processado" / "cache_parser"
INDICE = CACHE / "indice.csv"


def md5(caminho: Path) -> str:
    return hashlib.md5(caminho.read_bytes()).hexdigest()


def ler_com_cache(arquivo: Path, indice: dict, reler: bool):
    """Devolve (df, meta, alertas, origem). Usa o cache se o PDF e o parser não mudaram."""
    h = md5(arquivo)
    ent = indice.get(arquivo.name)
    csv_cache = CACHE / (arquivo.stem + ".csv")
    if (not reler and ent and ent["md5"] == h and ent["versao"] == PARSER_VERSAO
            and csv_cache.exists()):
        df = pd.read_csv(csv_cache, dtype=str, encoding="utf-8-sig") if ent["linhas"] != "0" else pd.DataFrame()
        return df, json.loads(ent["meta"]), [a for a in str(ent["alertas"]).split("; ") if a and a != "nan"], "cache"

    df, meta = parse_pdf(arquivo)
    alertas = validar(df)
    if meta.get("tipo_resultado") and not any(
        k in meta["tipo_resultado"] for k in ("FAIXA", "GERAL", "PCD", "DEFICI")
    ):
        alertas.append(f"PDF diz '{meta['tipo_resultado']}'")
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_cache, index=False, encoding="utf-8-sig")
    indice[arquivo.name] = {"arquivo": arquivo.name, "md5": h, "versao": PARSER_VERSAO,
                            "linhas": str(len(df)), "status": meta.get("status", ""),
                            "alertas": "; ".join(alertas), "meta": json.dumps(meta, ensure_ascii=False)}
    return df.astype(str).where(df.notna(), None) if len(df) else df, meta, alertas, "lido"


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "--reler":  # modo teste: um PDF só
        df, meta = parse_pdf(Path(sys.argv[1]))
        print(meta)
        print(df.head(10).to_string())
        print(f"{len(df)} linhas | alertas: {validar(df) or 'nenhum'}")
        sys.exit()
    reler = "--reler" in sys.argv

    catalogo = pd.read_csv(PASTA / "catalogo.csv")
    catalogo["caminho"] = [PASTA / "raw" / "pdfs" / str(a) / str(n)
                           for a, n in zip(catalogo["ano"], catalogo["arquivo"])]
    # Critério: o PDF existe em disco (e não o status do download desta execução)
    alvo = catalogo[
        catalogo["caminho"].map(Path.exists)
        & catalogo["secao"].fillna("").str.upper().str.contains("|".join(SECOES_ALVO))
    ].drop_duplicates("arquivo")

    indice = {}
    if INDICE.exists():
        indice = {r["arquivo"]: r for r in pd.read_csv(INDICE, dtype=str).fillna("").to_dict("records")}

    resultados, log, n_cache = [], [], 0
    for i, reg in enumerate(alvo.itertuples(), start=1):
        try:
            df, meta, alertas, origem = ler_com_cache(reg.caminho, indice, reler)
        except Exception as e:  # um PDF ruim não pode derrubar o lote inteiro
            print(f"[{i}/{len(alvo)}] {reg.arquivo} -> ERRO: {e}", flush=True)
            log.append({"arquivo": reg.arquivo, "linhas": 0, "origem": "erro", "alertas": f"ERRO: {e}"})
            continue
        if origem == "cache":
            n_cache += 1
        else:
            print(f"[{i}/{len(alvo)}] lendo {reg.arquivo}", flush=True)
        log.append({"arquivo": reg.arquivo, "linhas": len(df), "origem": origem, "alertas": "; ".join(alertas)})
        if df.empty:
            continue
        df = df.assign(
            ano=reg.ano, prova_site=reg.prova, secao_site=reg.secao, rotulo_site=reg.rotulo,
            arquivo=reg.arquivo, **{f"pdf_{k}": v for k, v in meta.items()},
        )
        resultados.append(df)

    # índice salvo sempre, mesmo que algo falhe depois: é o checkpoint
    if indice:
        pd.DataFrame(indice.values()).to_csv(INDICE, index=False, encoding="utf-8-sig")
    if not resultados:
        raise SystemExit("Nenhum resultado extraído. Confira dados/catalogo.csv e dados/raw/pdfs/.")

    base = pd.concat(resultados, ignore_index=True)
    base["sexo"] = base["categoria"].map(sexo_de).fillna(base["pdf_tipo_resultado"].map(sexo_de))
    base["tempo_seg"] = base["tempo"].map(tempo_para_segundos)
    base["peito"] = pd.to_numeric(base["peito"], errors="coerce").astype("Int64")

    saida = PASTA / "processado"
    saida.mkdir(exist_ok=True)
    base.to_csv(saida / "resultados_brutos.csv", index=False, encoding="utf-8-sig")
    log = pd.DataFrame(log)
    log.to_csv(saida / "log_parser.csv", index=False, encoding="utf-8-sig")

    print(f"\n{len(alvo)} PDFs: {n_cache} do cache, {len(alvo) - n_cache} lidos agora")
    print(f"{len(base):,} linhas de resultado | {base['arquivo'].nunique()} PDFs")
    novos_com_alerta = log[(log["alertas"] != "") & (log["origem"] != "cache")]
    print(f"PDFs lidos agora com alerta: {len(novos_com_alerta)}")
    if len(novos_com_alerta):
        print(novos_com_alerta.to_string(max_colwidth=90))
    print("Sexo não identificado:", base["sexo"].isna().sum())
