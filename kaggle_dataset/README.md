# 🏃 Ranking PJF de Corridas de Rua — Juiz de Fora (2022–2026)

**48.722 resultados · 50 provas · 16 séries de corrida · 17.787 atletas**

Base estruturada e padronizada dos resultados do **Ranking de Corridas de Rua da Prefeitura de Juiz de Fora (MG, Brasil)**, extraída de ~250 PDFs públicos publicados pela Secretaria de Esporte e Lazer (SEL).

> *English version below.*

---

## Por que este dataset existe

Os resultados oficiais existem apenas como PDFs separados por prova, sexo e categoria, sem identificador de atleta, com grafias inconsistentes e layouts que mudam entre anos. Isso torna impossível responder perguntas simples como *"a corrida de rua em Juiz de Fora está crescendo?"* ou *"quantos corredores voltam no ano seguinte?"*.

Este dataset transforma esses PDFs em três tabelas relacionais, prontas para análise.

## Arquivos

| Arquivo | Linhas | Granularidade |
|---|---|---|
| `races.csv` | 50 | 1 linha por prova (ano + evento + distância) |
| `results.csv` | 48.722 | 1 linha por atleta por prova |
| `athletes.csv` | 17.787 | 1 linha por atleta identificado |

Relacionamentos: `results.race_id → races.race_id` e `results.athlete_id → athletes.athlete_id`.

## Dicionário de dados

### `races.csv`

| Coluna | Tipo | Descrição |
|---|---|---|
| `race_id` | int | Identificador da prova |
| `year` | int | Ano da prova |
| `race_date` | date | Data da prova (AAAA-MM-DD) |
| `race_series` | text | Evento recorrente padronizado (ex.: `CORRIDA UNIMED`), para comparar edições entre anos |
| `race_name` | text | Nome da prova como consta no PDF oficial |
| `distance_km` | float | Distância oficial em km |
| `ranking_edition` | int | Edição do Ranking PJF (34º = 2022 … 38º = 2026) |
| `result_status` | text | `OFICIAL` ou `EXTRAOFICIAL` (ainda não homologado) |
| `finishers_overall` | int | Concluintes na classificação geral |
| `finishers_pcd` | int | Concluintes na classificação PCD |

### `results.csv`

| Coluna | Tipo | Descrição |
|---|---|---|
| `result_id` | int | Identificador do resultado |
| `race_id` | int | Prova (→ `races.csv`) |
| `athlete_id` | int | Atleta pseudonimizado (→ `athletes.csv`) |
| `classification` | text | `overall` (geral) ou `pcd` (pessoa com deficiência) |
| `sex` | text | `F` ou `M`, conforme a classificação oficial |
| `overall_position` | int | Colocação na classificação (geral ou PCD) do seu sexo |
| `age_group_min` / `age_group_max` | int | Faixa etária oficial (ex.: 30 e 34). `max` vazio = faixa aberta ("80 ou mais") |
| `age_group_position` | int | Colocação dentro da faixa etária |
| `city` | text | Cidade declarada pelo atleta |
| `team` | text | Equipe/assessoria declarada (vazio = sem equipe) |
| `time_seconds` | float | **Tempo de prova em segundos** — use esta coluna para cálculos |
| `time_hms` | text | Tempo em `h:mm:ss.d`, apenas para leitura |
| `pace_seconds_per_km` | float | **Pace em segundos por km** = `time_seconds / distance_km` — use para cálculos |
| `pace_min_km` | text | Pace em `m:ss` por km (base 60), apenas para leitura |
| `pace_suspect` | bool | `True` se o pace é mais rápido que 2:30/km (fisicamente impossível → erro de digitação na fonte) |
| `athlete_id_ambiguous` | bool | `True` se não foi possível atribuir o resultado a um atleta com segurança |

### `athletes.csv`

| Coluna | Tipo | Descrição |
|---|---|---|
| `athlete_id` | int | Identificador pseudonimizado |
| `sex` | text | `F` ou `M` |
| `birth_year_estimated` | int | Ano de nascimento **estimado** a partir das faixas etárias (margem ≈ ±2 anos). Vazio quando o atleta nunca apareceu em faixa etária (ex.: PCD) |
| `main_city` | text | Cidade mais frequente nos resultados |
| `races_count` | int | Nº de provas disputadas no período |
| `first_year` / `last_year` | int | Primeiro e último ano com resultado |
| `split_from_namesake` | bool | `True` se o mesmo nome foi separado em mais de uma pessoa (homônimos) |

## ⚠️ Atenção ao calcular pace e tempo

Pace é medido em **base 60** (minutos e segundos). **Não use minutos decimais.** Um pace de `5.28` minutos decimais equivale a **5:17/km**, e não 5:28. A leitura errada gera erro médio de ~20 s/km.

✅ Correto: calcule médias e medianas sobre `pace_seconds_per_km` e converta para `m:ss` só na exibição.

```python
mediana = results["pace_seconds_per_km"].median()   # 356.0
print(f"{int(mediana // 60)}:{round(mediana % 60):02d}/km")  # 5:56/km
```

## Metodologia (resumo)

1. **Coleta:** catálogo automático de todos os links de resultado do site da PJF (2022–2026) e download dos PDFs.
2. **Extração:** leitura dos PDFs pela **posição horizontal de cada palavra** (e não pelo texto corrido, que mistura colunas), validada por checagens automáticas: posições sequenciais, formato de tempo e contagem de linhas.
3. **Modelagem:**
   - A classificação **Faixa Etária contém os mesmos atletas da Geral** (99,98% dos tempos coincidem). Por isso ela foi incorporada como coluna (`age_group_*`) e não como linhas, o que evita contagem dupla.
   - **PCD** é uma classificação separada (atletas praticamente não aparecem na Geral) e entra como linhas próprias.
   - Resultados **extraoficiais** foram descartados quando existe a versão oficial.
4. **Identificação de atletas:** não existe ID nos PDFs. Atletas foram identificados por **nome normalizado + sexo + ano de nascimento implícito** nas faixas etárias. Mesmo nome com idades incompatíveis (ex.: pai e filho) vira pessoas diferentes. Mesmo nome duas vezes na mesma prova vira homônimos.

## Limitações conhecidas

- **Grafias diferentes do mesmo nome não são unidas** (ex.: com e sem um sobrenome do meio). O nº de atletas é, portanto, um **teto**: o real é um pouco menor, e a recorrência é levemente subestimada.
- **2022 começa em julho** e **2026 vai até setembro** (ano em andamento).
- A 14ª Corrida do Rodoviário (2026) está com `result_status = EXTRAOFICIAL`.
- Algumas provas usam faixas etárias de 10 anos (ex.: 30–39) em vez de 5.
- Os IDs (`race_id`, `result_id`, `athlete_id`) são **estáveis entre versões**: provas novas recebem números novos e não renumeram as antigas. Raramente, um dado novo une ou separa registros de atleta; nesse caso um `athlete_id` pode ser aposentado (nunca reutilizado).
- Erros da fonte foram corrigidos apenas quando inequívocos (ex.: `1:02::37.8`). Casos irrecuperáveis ficaram nulos ou marcados (`pace_suspect`).
- Equipes, Infantil e Premiação não estão incluídos.

## Privacidade

Os resultados são públicos, mas este dataset **não publica nomes nem números de peito**. Atletas são representados por `athlete_id`. A classificação PCD envolve dado pessoal sensível (LGPD, art. 5º, II) e é publicada apenas de forma pseudonimizada, para permitir análises de inclusão no esporte. Não tente reidentificar pessoas.

## Ideias de análise

- A participação feminina subiu de **42% (2022) para 50% (2025)**. Em quais provas e faixas etárias?
- **57% dos atletas correram uma única prova** do ranking. Que fatores estão associados a voltar?
- Como evolui o pace mediano de quem corre várias edições da mesma série?
- Existe efeito de distância, horário (*Night Run*) ou equipe no desempenho?
- Quais faixas etárias mais cresceram?

## Fonte e licença

- **Fonte:** Prefeitura de Juiz de Fora – Secretaria de Esporte e Lazer (SEL), *Ranking PJF de Corridas de Rua – Resultado Final de Provas* (PDFs públicos em pjf.mg.gov.br).
- Este é um trabalho **derivado e independente**, sem vínculo com a Prefeitura. Os resultados oficiais são os publicados pela PJF.
- **Licença:** CC BY-SA 4.0. Cite a fonte original e este dataset.
- **Autor:** Victor Ramos Alves de Matos — [portfólio](https://oceanthief.github.io/victor-ramos-site/)

---

# 🇬🇧 English

**Juiz de Fora (Brazil) Street Running Ranking, 2022–2026.** A clean, relational dataset built from ~250 public result PDFs published by the city government.

**Files:** `races.csv` (50 races), `results.csv` (48,722 results, one row per athlete per race), `athletes.csv` (17,787 pseudonymized athletes). Join on `race_id` and `athlete_id`.

**Key modeling choices**

- The *age group* ranking contains the same athletes as the *overall* ranking, so it is stored as columns (`age_group_min`, `age_group_max`, `age_group_position`), not extra rows.
- `pcd` = para-athletes (people with disabilities), a separate official classification.
- Athletes were identified without any ID in the source: normalized name + sex + birth year implied by the official age groups. Namesakes with incompatible ages were split.

**Pace:** use `pace_seconds_per_km` for any math, and format as `m:ss` only for display. Never treat decimal minutes as min:sec (5.28 min = 5:17/km).

**Limitations:** spelling variants of the same name are not merged, so the athlete count is an upper bound. 2022 starts in July and 2026 is partial (through September). Values such as city, team and race names are in Portuguese.

**Privacy:** no names or bib numbers are published.

**Source:** Prefeitura de Juiz de Fora – SEL (public PDFs). An independent derived work. License: CC BY-SA 4.0.
