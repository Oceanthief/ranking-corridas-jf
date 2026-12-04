# Modelo de dados — `ranking_pjf.duckdb`

Banco analítico em **DuckDB**, no formato **esquema estrela**: uma tabela fato no centro (os resultados) e tabelas de dimensão ao redor (provas, atletas).

**Por que DuckDB?** É um banco analítico em um único arquivo, sem servidor para instalar, com SQL completo e muito rápido para agregações. É ideal para um projeto local reprodutível. O Power BI e o Excel consomem as exportações.

## Diagrama

```mermaid
erDiagram
    dim_prova ||--o{ fato_resultado : "tem"
    dim_atleta ||--o{ map_resultado_atleta : "é"
    fato_resultado ||--|| map_resultado_atleta : "pertence a"

    dim_prova {
        bigint prova_id PK
        bigint ano
        timestamp data
        varchar serie
        varchar prova_nome
        double distancia_km
        bigint edicao_ranking
        varchar status
    }
    fato_resultado {
        bigint resultado_id PK
        bigint prova_id FK
        varchar classificacao
        varchar sexo
        bigint posicao_geral
        varchar atleta
        varchar cidade
        varchar equipe
        bigint peito
        varchar tempo
        double tempo_seg
        double faixa_min
        double faixa_max
        bigint posicao_faixa
    }
    dim_atleta {
        bigint atleta_id PK
        varchar nome
        varchar sexo
        int nasc_estimado
        bigint provas
        bool tem_homonimo
    }
    map_resultado_atleta {
        bigint resultado_id FK
        bigint atleta_id FK
        bool ambiguo
    }
```

## Tabelas

### `dim_prova` — 50 linhas (criada no 03)
Uma linha por **prova**, ou seja, por ano + evento + distância. A Meia Maratona de 2024, com 5, 10 e 21 km, são 3 provas.

| Coluna | Descrição |
|---|---|
| `prova_id` | Chave primária |
| `serie` | Evento recorrente padronizado (curadoria manual em `dados/series_provas.csv`) |
| `prova_nome` | Nome como no PDF |
| `status` | `OFICIAL` / `EXTRAOFICIAL` |

### `fato_resultado` — 48.722 linhas (criada no 03)
Uma linha por **atleta por prova**. Grão: `(prova_id, classificacao, sexo, atleta)`.

- `classificacao`: `GERAL` ou `PCD`. A **Faixa Etária não gera linhas**: ela preenche `faixa_min`, `faixa_max` e `posicao_faixa` da linha do Geral (ver decisão D3).
- `tempo`: texto original do PDF (já corrigido quando havia erro de digitação). `tempo_seg`: o mesmo valor em segundos, para cálculo.
- `faixa_original`: o texto da faixa como no PDF, mantido para auditoria.

### `dim_atleta` — 17.787 linhas (criada no 04)
Uma linha por **pessoa identificada**. `nasc_estimado` é o meio do cruzamento dos intervalos de nascimento implícitos em cada faixa etária em que o atleta apareceu (30–34 em 2024 e 35–39 em 2026 → nasceu entre 1989 e 1991 → 1990). Quem só aparece em faixa aberta ("80 ou mais") é estimado perto do início dela. Vazio para quem nunca teve faixa (PCD). Ver decisão D8.

### `map_resultado_atleta` (criada no 04)
Liga cada resultado a um atleta. É uma tabela separada, e não uma coluna na fato, para que o 04 possa ser rodado de novo sem recriar a fato. `ambiguo = true` indica homônimo sem faixa etária, que não pôde ser atribuído com segurança.

## IDs estáveis (`dados/ids/`)

| Arquivo | Conteúdo | Regra |
|---|---|---|
| `provas.csv` | `prova_id` ↔ ano + nome + distância | Prova nova recebe o próximo número |
| `resultados.csv` | `resultado_id` ↔ chave natural do resultado | Chave antiga que sai (ex.: extraoficial trocado) fica registrada; o número não é reutilizado |
| `atletas.csv` | `resultado_id` → `atleta_id` da última execução | Base para herdar o `atleta_id` na próxima |
| `contadores.json` | Próximo número livre de cada ID | Garante que nenhum ID seja reaproveitado |

Esses arquivos são o "estado" do projeto: **não apague**. Eles entram no backup automático (`dados/backups/`).

## Views (consultas prontas)

| View | Uso |
|---|---|
| `vw_resultados` | Fato + prova + **pace calculado**. Criada no 03 |
| `vw_resultados_atleta` | `vw_resultados` + `atleta_id`. **Use esta para análises.** Criada no 04 |

## Como o pace é calculado

Na view `vw_resultados`:

```sql
ROUND(f.tempo_seg / p.distancia_km, 1)                    AS pace_seg_km,   -- número
printf('%d:%02d', (f.tempo_seg / p.distancia_km)::INT // 60,
                  (f.tempo_seg / p.distancia_km)::INT % 60) AS pace_mmss,     -- texto m:ss
(f.tempo_seg / p.distancia_km) < 150                      AS pace_suspeito
```

| Coluna | Tipo | Para quê |
|---|---|---|
| `pace_seg_km` | número (segundos/km) | **Todo cálculo:** média, mediana, ranking, gráfico |
| `pace_mmss` | texto `m:ss` | Só exibição |
| `pace_suspeito` | booleano | Pace < 2:30/km, mais rápido que o recorde mundial dos 10 km (~2:37/km). Indica erro da fonte |

**Regra:** pace e tempo são grandezas em **base 60**. Calcule sempre em segundos e formate como `m:ss` só na apresentação. Minutos decimais (ex.: 5,28) parecem `5:28`, mas valem `5:17`, um erro médio de ~20 s/km se lidos como minuto:segundo.

O pace usa a **distância oficial** da prova. Se o percurso real diferir (medição de GPS), o pace é relativo à distância anunciada.

## Consultas de exemplo

```sql
-- Evolução de uma série: participantes e pace mediano por edição
SELECT ano, distancia_km, COUNT(*) AS atletas,
       printf('%d:%02d', median(pace_seg_km)::INT // 60, median(pace_seg_km)::INT % 60) AS pace_mediano
FROM vw_resultados_atleta
WHERE serie = 'CORRIDA UNIMED' AND classificacao = 'GERAL' AND NOT pace_suspeito
GROUP BY ALL ORDER BY ano;

-- Retenção: atletas por nº de anos distintos em que correram
SELECT anos, COUNT(*) AS atletas
FROM (SELECT atleta_id, COUNT(DISTINCT ano) AS anos FROM vw_resultados_atleta GROUP BY 1)
GROUP BY 1 ORDER BY 1;
```
