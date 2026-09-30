"""
Ranking PJF — Etapa 7: exporta o dataset PÚBLICO para o Kaggle.

Diferença para o Excel (05): este é o dataset que vai para a internet, então
  - NÃO publica nome do atleta nem nº de peito (pseudonimização: fica só o athlete_id)
  - colunas em inglês (snake_case), para alcance internacional no Kaggle
  - tempos em SEGUNDOS (número, para cálculo) + texto em base 60 (só para leitura)

Entrada: dados/ranking_pjf.duckdb
Saída  : ../kaggle_dataset/  (pasta irmã de pipeline/)  -> races.csv, results.csv, athletes.csv
"""
from pathlib import Path

import duckdb
import pandas as pd

RAIZ_PIPELINE = Path(__file__).resolve().parents[1]
BANCO = RAIZ_PIPELINE / "dados" / "ranking_pjf.duckdb"
DESTINO = RAIZ_PIPELINE.parent / "kaggle_dataset"

INCLUIR_PCD = True  # PCD = dado sensível (LGPD). Publicado só com ID pseudônimo. False = exclui.


def seg_para_hms(s):
    """2629.5 -> '0:43:49.5' (tempo de prova, base 60)"""
    if pd.isna(s):
        return None
    h, resto = divmod(float(s), 3600)
    m, seg = divmod(resto, 60)
    return f"{int(h)}:{int(m):02d}:{seg:04.1f}"


def seg_para_mss(s):
    """316.8 -> '5:17' (pace por km, base 60, arredondado ao segundo)"""
    if pd.isna(s):
        return None
    total = round(float(s))
    return f"{total // 60}:{total % 60:02d}"


with duckdb.connect(str(BANCO), read_only=True) as con:
    races = con.sql("""
        SELECT p.prova_id AS race_id, p.ano AS year, CAST(p.data AS DATE) AS race_date,
               p.serie AS race_series, p.prova_nome AS race_name,
               p.distancia_km AS distance_km, p.edicao_ranking AS ranking_edition,
               p.status AS result_status,
               COUNT(*) FILTER (WHERE f.classificacao = 'GERAL') AS finishers_overall,
               COUNT(*) FILTER (WHERE f.classificacao = 'PCD')   AS finishers_pcd
        FROM dim_prova p LEFT JOIN fato_resultado f USING (prova_id)
        GROUP BY p.prova_id, p.ano, p.data, p.serie, p.prova_nome, p.distancia_km,
                 p.edicao_ranking, p.status
        ORDER BY p.data, p.distancia_km
    """).df()

    results = con.sql("""
        SELECT resultado_id AS result_id, prova_id AS race_id, atleta_id AS athlete_id,
               CASE classificacao WHEN 'GERAL' THEN 'overall' ELSE 'pcd' END AS classification,
               sexo AS sex, posicao_geral AS overall_position,
               faixa_min::INT AS age_group_min, faixa_max::INT AS age_group_max,
               posicao_faixa AS age_group_position,
               cidade AS city, equipe AS team,
               tempo_seg AS time_seconds, pace_seg_km AS pace_seconds_per_km,
               COALESCE(pace_suspeito, FALSE) AS pace_suspect, ambiguo AS athlete_id_ambiguous
        FROM vw_resultados_atleta
        ORDER BY data, distancia_km, classificacao, sexo, posicao_geral
    """).df()

    athletes = con.sql("""
        SELECT atleta_id AS athlete_id, sexo AS sex, nasc_estimado::INT AS birth_year_estimated,
               cidade AS main_city, provas AS races_count,
               primeiro_ano AS first_year, ultimo_ano AS last_year,
               tem_homonimo AS split_from_namesake
        FROM dim_atleta ORDER BY atleta_id
    """).df()

if not INCLUIR_PCD:
    pcd_ids = set(results.loc[results["classification"] == "pcd", "athlete_id"])
    results = results[results["classification"] != "pcd"]
    athletes = athletes[~athletes["athlete_id"].isin(pcd_ids - set(results["athlete_id"]))]
    races = races.drop(columns="finishers_pcd")

# versões legíveis em base 60, ao lado dos números
results.insert(results.columns.get_loc("time_seconds") + 1, "time_hms",
               results["time_seconds"].map(seg_para_hms))
results.insert(results.columns.get_loc("pace_seconds_per_km") + 1, "pace_min_km",
               results["pace_seconds_per_km"].map(seg_para_mss))

# ---------------------------------------------------------------- checagens antes de publicar
assert results["result_id"].is_unique, "result_id duplicado"
assert set(results["race_id"]) <= set(races["race_id"]), "resultado sem prova"
assert set(results["athlete_id"]) <= set(athletes["athlete_id"]), "resultado sem atleta"
proibidas = {"atleta", "atleta_norm", "peito", "nome", "athlete_name", "bib"}
for df in (races, results, athletes):
    assert not proibidas & set(df.columns), "coluna com dado pessoal direto!"

DESTINO.mkdir(exist_ok=True)
races.to_csv(DESTINO / "races.csv", index=False, encoding="utf-8")
results.to_csv(DESTINO / "results.csv", index=False, encoding="utf-8")
athletes.to_csv(DESTINO / "athletes.csv", index=False, encoding="utf-8")

print(f"Dataset Kaggle gerado em: {DESTINO}")
print(f"  races.csv:    {len(races):>6,} linhas")
print(f"  results.csv:  {len(results):>6,} linhas")
print(f"  athletes.csv: {len(athletes):>6,} linhas")
