"""
Ranking PJF — Etapa 4: identificar o MESMO atleta em provas diferentes.

Não existe CPF nem ID nos PDFs. Então usamos três sinais:
  1. NOME normalizado (sem acento, sem "DE/DA/DOS") + SEXO  -> candidatos
  2. ANO DE NASCIMENTO implícito na faixa etária:
       quem está na faixa 30-34 em 2024 nasceu entre 1989 e 1994.
       Se o mesmo nome aparece como 30-34 e como 55-59, são DUAS pessoas (pai e filho, homônimos).
  3. Uma pessoa não corre duas vezes a mesma prova -> mesmo nome na mesma prova = homônimos.

ID ESTÁVEL: o atleta_id de uma execução é herdado da anterior. Cada grupo de resultados
recebe o ID que a maioria dos seus resultados já tinha (dados/ids/atletas.csv). Atleta
novo ganha o próximo número livre; números nunca são reutilizados.

Entrada: banco gerado pelo 03 (pelo executar_tudo.py, o banco novo montado à parte)
Saída  : dim_atleta, map_resultado_atleta e a view vw_resultados_atleta
         dados/processado/atletas_revisar.csv (casos ambíguos, para conferência humana)
"""
import json
import os
import re
import unicodedata
from pathlib import Path

import duckdb
import pandas as pd

PASTA = Path("dados")
BANCO_ATUAL = PASTA / "ranking_pjf.duckdb"
# Pelo executar_tudo.py, o 03 monta o banco novo à parte e este script completa o mesmo
# arquivo; o orquestrador só troca o banco atual por ele depois que tudo deu certo.
BANCO = Path(os.environ.get("RANKING_BANCO_DESTINO") or BANCO_ATUAL)
REG_ATLETAS = PASTA / "ids" / "atletas.csv"     # (resultado_id, atleta_id) da última execução
CONTADORES = PASTA / "ids" / "contadores.json"
TOLERANCIA = 1  # anos: a idade da faixa pode ser calculada na data da prova ou em 31/12
PARTICULAS = {"DE", "DA", "DO", "DOS", "DAS", "E", "D"}


def chave_nome(nome: str) -> str:
    """'ANA EXEMPLO DE SOUZA LIMA' e 'ANA EXEMPLO SOUZA LIMA' -> mesma chave."""
    t = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().upper()
    t = re.sub(r"[^A-Z ]", " ", t).replace(" JR ", " JUNIOR ")
    return " ".join(p for p in t.split() if p not in PARTICULAS)


def agrupar(grupo: pd.DataFrame) -> pd.Series:
    """Recebe todos os resultados de um mesmo nome+sexo e devolve um nº de 'pessoa'
    para cada linha. Algoritmo guloso: ordena pelo ano de nascimento provável e vai
    abrindo uma pessoa nova sempre que o intervalo de nascimento não é compatível."""
    com_idade = grupo[grupo["nasc_min"].notna()].sort_values(["nasc_max", "nasc_min"])
    pessoas = []  # cada item: {"min":, "max":, "provas": set(), "idx": []}
    for idx, r in com_idade.iterrows():
        alvo = None
        for p in pessoas:
            compativel = (r["nasc_min"] - TOLERANCIA <= p["max"]) and (r["nasc_max"] + TOLERANCIA >= p["min"])
            if compativel and r["prova_id"] not in p["provas"]:
                alvo = p
                break
        if alvo is None:
            alvo = {"min": r["nasc_min"], "max": r["nasc_max"], "provas": set(), "idx": []}
            pessoas.append(alvo)
        alvo["min"], alvo["max"] = max(alvo["min"], r["nasc_min"]), min(alvo["max"], r["nasc_max"])
        # se a interseção inverteu por causa da tolerância, mantém um intervalo válido
        if alvo["min"] > alvo["max"]:
            alvo["min"], alvo["max"] = alvo["max"], alvo["min"]
        alvo["provas"].add(r["prova_id"])
        alvo["idx"].append(idx)

    resultado = pd.Series(index=grupo.index, dtype="object")
    for n, p in enumerate(pessoas):
        resultado.loc[p["idx"]] = n

    # Linhas SEM faixa (PCD, provas sem faixa): só dá para atribuir se não houver dúvida
    sem_idade = grupo[grupo["nasc_min"].isna()]
    for idx, r in sem_idade.iterrows():
        livres = [n for n, p in enumerate(pessoas) if r["prova_id"] not in p["provas"]]
        if len(pessoas) <= 1 and livres:
            resultado.loc[idx] = 0
            pessoas[0]["provas"].add(r["prova_id"]) if pessoas else None
        elif not pessoas:
            resultado.loc[idx] = 0
            pessoas.append({"min": None, "max": None, "provas": {r["prova_id"]}, "idx": [idx]})
        else:
            resultado.loc[idx] = f"ambiguo_{idx}"  # homônimos e sem idade: não arrisca
    return resultado


def estimar_nascimento(res: pd.DataFrame) -> pd.Series:
    """Ano de nascimento mais provável de cada atleta: o meio do CRUZAMENTO das faixas em
    que ele apareceu ('30-34 em 2024' = nasceu entre 1989 e 1994; '35-39 em 2026' = entre
    1986 e 1991; as duas juntas = entre 1989 e 1991 -> 1990).
    Faixa aberta ('80 ou mais') só limita de um lado. Quem só tem faixa aberta é estimado
    perto do início dela (+2 anos). Antes, o limite artificial de 100 anos colocava quem
    corria na faixa '80 ou mais' com uns 90 anos.
    Recebe atleta_id, ano, faixa_min e faixa_max; devolve um ano (Int64) por atleta_id."""
    lim = pd.DataFrame({
        "atleta_id": res["atleta_id"],
        "hi": res["ano"] - res["faixa_min"],       # nasceu no máximo neste ano
        "lo": res["ano"] - res["faixa_max"] - 1,   # no mínimo neste (NaN: faixa aberta ou sem faixa)
    }).groupby("atleta_id")
    hi, lo = lim["hi"].min(), lim["lo"].max()
    return ((lo + hi) / 2).where(lo.notna(), hi - 2).round().astype("Int64")


def mapa_anterior():
    """IDs da execução anterior. Na 1ª vez, lê do banco atual (preserva o que já foi publicado)."""
    if REG_ATLETAS.exists():
        return pd.read_csv(REG_ATLETAS)
    if BANCO_ATUAL.exists():
        with duckdb.connect(str(BANCO_ATUAL), read_only=True) as con:
            if "map_resultado_atleta" in {t[0] for t in con.sql("SHOW TABLES").fetchall()}:
                return con.sql("SELECT resultado_id, atleta_id FROM map_resultado_atleta").df()
    return pd.DataFrame(columns=["resultado_id", "atleta_id"])


def main():
    with duckdb.connect(str(BANCO)) as con:
        res = con.sql("""
            SELECT f.resultado_id, f.prova_id, f.sexo, f.atleta, f.cidade, f.classificacao,
                   f.faixa_min, f.faixa_max, p.ano, p.data
            FROM fato_resultado f JOIN dim_prova p USING (prova_id)
            WHERE f.atleta IS NOT NULL
        """).df()

    res["chave"] = res["atleta"].map(chave_nome)
    # nascimento provável: idade entre faixa_min e faixa_max no ano da prova
    res["nasc_max"] = res["ano"] - res["faixa_min"]
    # faixa aberta ("80 ou mais") -> limite de 100 anos; SEM faixa -> nascimento desconhecido.
    # Os 100 anos servem só para AGRUPAR (aceitam qualquer idade acima do início da faixa);
    # a estimativa do ano de nascimento não usa esse limite (ver estimar_nascimento).
    res["nasc_min"] = (res["ano"] - res["faixa_max"].fillna(100) - 1).where(res["faixa_min"].notna())

    res["pessoa"] = (
        res.groupby(["chave", "sexo"], dropna=False, group_keys=False)
        .apply(agrupar, include_groups=False)
    )
    res["ambiguo"] = res["pessoa"].astype(str).str.startswith("ambiguo")
    res["grupo"] = res.groupby(["chave", "sexo", "pessoa"], dropna=False).ngroup()

    # ------------------------------------------------------------ herança de IDs
    anterior = mapa_anterior()
    contadores = json.loads(CONTADORES.read_text()) if CONTADORES.exists() else {}
    proximo = max(int(contadores.get("proximo_atleta_id", 1)),
                  int(anterior["atleta_id"].max()) + 1 if len(anterior) else 1)

    # sobreposição: quantos resultados de cada grupo novo tinham cada ID antigo
    sob = (res[["resultado_id", "grupo"]].merge(anterior, on="resultado_id")
           .groupby(["grupo", "atleta_id"]).size().rename("n").reset_index()
           .sort_values(["n", "atleta_id"], ascending=[False, True]))
    herdado, usados = {}, set()
    for g, aid, _ in sob.itertuples(index=False):   # guloso: maior sobreposição primeiro
        if g not in herdado and aid not in usados:
            herdado[g] = int(aid)
            usados.add(aid)
    novos_grupos = sorted(set(res["grupo"]) - set(herdado))
    for g in novos_grupos:
        herdado[g] = proximo
        proximo += 1
    res["atleta_id"] = res["grupo"].map(herdado).astype(int)
    aposentados = set(anterior["atleta_id"]) - usados
    contadores["proximo_atleta_id"] = proximo
    REG_ATLETAS.parent.mkdir(parents=True, exist_ok=True)
    CONTADORES.write_text(json.dumps(contadores, indent=2))
    res[["resultado_id", "atleta_id"]].to_csv(REG_ATLETAS, index=False)
    print(f"IDs de atleta: {len(usados):,} mantidos | {len(novos_grupos):,} novos | "
          f"{len(aposentados):,} aposentados (atleta unido/separado por dado novo)")

    # ------------------------------------------------------------ dim_atleta
    dim_atleta = (
        res.sort_values("data")
        .groupby("atleta_id")
        .agg(nome=("atleta", lambda s: s.mode().iloc[0]),       # grafia mais frequente
             sexo=("sexo", "first"),
             cidade=("cidade", lambda s: s.mode().iloc[0] if s.notna().any() else None),
             provas=("prova_id", "nunique"),
             primeiro_ano=("ano", "min"), ultimo_ano=("ano", "max"),
             homonimos=("chave", "first"),
             ambiguo=("ambiguo", "any"))
        .reset_index()
    )
    dim_atleta.insert(3, "nasc_estimado", dim_atleta["atleta_id"].map(estimar_nascimento(res)).astype("Int64"))
    qtd_pessoas = dim_atleta.groupby(["homonimos", "sexo"], dropna=False)["atleta_id"].transform("count")
    dim_atleta["tem_homonimo"] = qtd_pessoas > 1
    dim_atleta = dim_atleta.drop(columns="homonimos")

    mapa = res[["resultado_id", "atleta_id", "ambiguo"]]

    with duckdb.connect(str(BANCO)) as con:
        con.register("df_atleta", dim_atleta)
        con.register("df_mapa", mapa)
        con.execute("CREATE OR REPLACE TABLE dim_atleta AS SELECT * FROM df_atleta")
        con.execute("CREATE OR REPLACE TABLE map_resultado_atleta AS SELECT * FROM df_mapa")
        con.execute("""
            CREATE OR REPLACE VIEW vw_resultados_atleta AS
            SELECT v.*, m.atleta_id, m.ambiguo
            FROM vw_resultados v JOIN map_resultado_atleta m USING (resultado_id)
        """)

    revisar = dim_atleta[dim_atleta["tem_homonimo"] | dim_atleta["ambiguo"]]
    revisar.sort_values(["nome", "nasc_estimado"]).to_csv(
        PASTA / "processado" / "atletas_revisar.csv", index=False, encoding="utf-8-sig")

    print(f"Resultados: {len(res):,} | Nomes (chave+sexo): {res.groupby(['chave','sexo']).ngroups:,}")
    print(f"Atletas identificados: {len(dim_atleta):,}")
    print(f"Nomes separados em 2+ pessoas (homônimos): "
          f"{dim_atleta[dim_atleta['tem_homonimo']].groupby(['nome']).ngroups:,}")
    print(f"Resultados ambíguos (sem idade e com homônimo): {res['ambiguo'].sum():,}")
    print("\nAtletas por nº de provas disputadas:")
    print(pd.cut(dim_atleta["provas"], [0, 1, 2, 5, 10, 20, 100],
                 labels=["1", "2", "3-5", "6-10", "11-20", "21+"]).value_counts().sort_index().to_string())


if __name__ == "__main__":
    main()
