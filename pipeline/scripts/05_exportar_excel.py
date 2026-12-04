"""
Ranking PJF — Etapa 5: exporta o banco para uma planilha Excel.

Entrada: dados/ranking_pjf.duckdb (depois do 03 e do 04)
Saída  : dados/Ranking_PJF_Corridas_2022_<último ano>.xlsx
   Resultados -> 1 linha por atleta por prova (a tabela principal)
   Provas     -> as 50 provas com série, data, distância e nº de atletas
   Atletas    -> 1 linha por atleta, com nº de provas e ano de nascimento estimado
   Leia-me    -> o que é cada aba e as limitações

O banco continua sendo a fonte oficial; a planilha é uma FOTO dele para consulta.
Se rodar o pipeline de novo, rode este script também.

Instalar: pip install openpyxl
"""
from pathlib import Path

import duckdb
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PASTA = Path("dados")
BANCO = PASTA / "ranking_pjf.duckdb"
with duckdb.connect(str(BANCO), read_only=True) as _con:
    # fetchall(), e não fetchone(): no DuckDB 2.0, sql(...).fetchone() não existe e
    # execute(...).fetchone() deixa o resultado pela metade, travando a consulta seguinte
    ANO_FINAL = _con.execute("SELECT MAX(ano) FROM dim_prova").fetchall()[0][0]
SAIDA = PASTA / f"Ranking_PJF_Corridas_2022_{ANO_FINAL}.xlsx"  # o nome acompanha o último ano

with duckdb.connect(str(BANCO), read_only=True) as con:
    resultados = con.sql("""
        SELECT ano AS "Ano", strftime(data, '%d/%m/%Y') AS "Data", serie AS "Série",
               prova_nome AS "Prova", distancia_km AS "Distância (km)",
               status AS "Status", classificacao AS "Classificação", sexo AS "Sexo",
               posicao_geral AS "Posição geral", atleta_id AS "ID atleta",
               atleta AS "Atleta", cidade AS "Cidade", equipe AS "Equipe",
               peito AS "Nº peito",
               tempo_seg / 86400.0 AS "Tempo",            -- fração de dia = hora do Excel
               pace_seg_km / 86400.0 AS "Pace (min/km)",
               pace_seg_km AS "Pace (seg/km)",
               CASE WHEN pace_suspeito THEN 'Sim' END AS "Pace suspeito",
               CASE WHEN faixa_max IS NULL AND faixa_min IS NOT NULL
                    THEN faixa_min::INT || '+'
                    ELSE faixa_min::INT || '-' || faixa_max::INT END AS "Faixa etária",
               posicao_faixa AS "Posição na faixa"
        FROM vw_resultados_atleta
        ORDER BY data, distancia_km, classificacao, sexo, posicao_geral
    """).df()

    provas = con.sql("""
        SELECT p.prova_id AS "ID prova", p.ano AS "Ano", strftime(p.data, '%d/%m/%Y') AS "Data",
               p.serie AS "Série", p.prova_nome AS "Prova", p.distancia_km AS "Distância (km)",
               p.status AS "Status",
               COUNT(*) FILTER (WHERE f.classificacao = 'GERAL' AND f.sexo = 'F') AS "Atletas (F)",
               COUNT(*) FILTER (WHERE f.classificacao = 'GERAL' AND f.sexo = 'M') AS "Atletas (M)",
               COUNT(*) FILTER (WHERE f.classificacao = 'PCD') AS "Atletas PCD",
               COUNT(*) AS "Total"
        FROM dim_prova p LEFT JOIN fato_resultado f USING (prova_id)
        GROUP BY p.prova_id, p.ano, p.data, p.serie, p.prova_nome, p.distancia_km, p.status
        ORDER BY p.data, p.distancia_km
    """).df()

    atletas = con.sql("""
        SELECT atleta_id AS "ID atleta", nome AS "Atleta", sexo AS "Sexo",
               nasc_estimado::INT AS "Nascimento (estimado)", cidade AS "Cidade",
               provas AS "Nº de provas", primeiro_ano AS "Primeiro ano",
               ultimo_ano AS "Último ano",
               CASE WHEN tem_homonimo THEN 'Sim' ELSE 'Não' END AS "Tem homônimo"
        FROM dim_atleta ORDER BY provas DESC, nome
    """).df()

leia_me = pd.DataFrame({"Informação": [
    "Fonte: Ranking PJF de Corridas de Rua — Secretaria de Esporte e Lazer de Juiz de Fora (resultados em PDF).",
    f"Período: 2022 a {ANO_FINAL}. Status EXTRAOFICIAL = resultado ainda não homologado.",
    "Resultados: Geral e PCD. A faixa etária é uma coluna (os mesmos atletas do Geral), não linhas extras.",
    "Equipes, Infantil e Premiação não estão incluídos.",
    "ID atleta: identificação por nome + sexo + faixa etária. Grafias diferentes do mesmo nome NÃO são unidas.",
    "Os IDs (prova, resultado, atleta) são estáveis entre atualizações: provas novas não renumeram as antigas.",
    "Nascimento (estimado): deduzido das faixas etárias; margem de ~2 anos. Vazio para PCD (sem faixa).",
    "Tempo e Pace são valores de hora do Excel (formato m:ss): podem ser ordenados, filtrados e somados.",
    "Pace (seg/km) = tempo ÷ distância oficial, em segundos. Use esta coluna para médias e gráficos.",
    "Pace suspeito = mais rápido que 2:30/km (fisicamente impossível): erro de digitação no PDF oficial.",
    f"Gerado a partir de {BANCO.name}.",
]})


# Colunas de tempo: valor numérico, exibição sexagesimal (base 60)
FORMATOS_TEMPO = {"Tempo": "[h]:mm:ss.0", "Pace (min/km)": "[m]:ss"}


def formatar_tempos(ws):
    cabecalho = {c.value: c.column for c in ws[1]}
    for nome, fmt in FORMATOS_TEMPO.items():
        if nome in cabecalho:
            for (cel,) in ws.iter_rows(min_row=2, min_col=cabecalho[nome], max_col=cabecalho[nome]):
                cel.number_format = fmt


def formatar(ws, larguras_max=45):
    ws.freeze_panes = "A2"                       # cabeçalho fixo ao rolar
    ws.auto_filter.ref = ws.dimensions           # filtros em todas as colunas
    for cel in ws[1]:
        cel.font = Font(name="Arial", bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor="1F4E78")
        cel.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for i, col in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 300)), start=1):
        largura = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[get_column_letter(i)].width = min(max(largura + 2, 8), larguras_max)


try:
    xw = pd.ExcelWriter(SAIDA, engine="openpyxl")
except PermissionError:
    raise SystemExit(f"Não consegui gravar {SAIDA}: a planilha está aberta no Excel. "
                     "Feche e rode: python executar_tudo.py --desde 5")
with xw:
    for nome, df in [("Resultados", resultados), ("Provas", provas),
                     ("Atletas", atletas), ("Leia-me", leia_me)]:
        df.to_excel(xw, sheet_name=nome, index=False)
        formatar(xw.sheets[nome], larguras_max=120 if nome == "Leia-me" else 45)
        if nome == "Resultados":
            formatar_tempos(xw.sheets[nome])
            for col in ("Tempo", "Pace (min/km)"):  # largura fixa: o valor bruto é uma fração
                letra = get_column_letter(list(df.columns).index(col) + 1)
                xw.sheets[nome].column_dimensions[letra].width = 13

print(f"Planilha gerada: {SAIDA}")
print(f"  Resultados: {len(resultados):,} | Provas: {len(provas)} | Atletas: {len(atletas):,}")
