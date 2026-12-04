# Ranking PJF de Corridas de Rua — Juiz de Fora (2022–2026)

[![testes](https://github.com/Oceanthief/ranking-corridas-jf/actions/workflows/testes.yml/badge.svg)](https://github.com/Oceanthief/ranking-corridas-jf/actions/workflows/testes.yml)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-1.x-FFF000?logo=duckdb&logoColor=black)

Pipeline em Python que transforma **~400 PDFs públicos** de resultados de corrida da Prefeitura de Juiz de Fora em um **banco analítico em DuckDB**, uma planilha Excel e um dataset público pseudonimizado.

**48.723 resultados · 50 provas · 16 séries · 17.788 atletas identificados sem nenhum ID na fonte.**

## O problema

Os resultados oficiais só existem como PDFs separados por prova, sexo e categoria. Não há identificador de atleta, os nomes de prova e as faixas etárias aparecem escritos de dezenas de formas e há erros de digitação. Com os dados assim, não dá para responder perguntas simples como *"o número de corredores está crescendo?"* ou *"quantas pessoas voltam a correr?"*.

## Arquitetura

```mermaid
flowchart LR
    A[Site PJF] -->|01 catálogo + download| B[(dados/raw<br/>PDFs originais)]
    B -->|02 parser por posição| C[resultados_brutos.csv<br/>97.670 linhas]
    C -->|03 limpeza + modelagem| D[(ranking_pjf.duckdb<br/>dim_prova · fato_resultado)]
    S[series_provas.csv<br/>curadoria manual] --> D
    D -->|04 identificação de atletas| D
    D -->|05| E[Excel completo<br/>uso interno]
    D -->|06 pseudonimização| F[kaggle_dataset/<br/>público]
```

| Etapa | Script | O que faz | Saída |
|---|---|---|---|
| 1 | `01_catalogo_download.py` | Varre as páginas de 2022–2026 e baixa os PDFs | `dados/catalogo.csv`, `dados/raw/` |
| 2 | `02_parser_pdf.py` | Extrai as tabelas dos PDFs e valida | `dados/processado/resultados_brutos.csv` |
| 3 | `03_modelagem_duckdb.py` | Limpa, une Geral + Faixa, cria as séries e o pace | `dim_prova`, `fato_resultado`, `qualidade.csv` |
| 4 | `04_atletas.py` | Identifica o mesmo atleta entre provas | `dim_atleta`, `map_resultado_atleta` |
| 5 | `05_exportar_excel.py` | Planilha com nomes, para consulta | `dados/Ranking_PJF_Corridas_2022_2026.xlsx` |
| 6 | `06_exportar_kaggle.py` | Dataset público sem dados pessoais diretos | `kaggle_dataset/*.csv` |

Modelo de dados completo em [`pipeline/docs/modelo_dados.md`](pipeline/docs/modelo_dados.md). O raciocínio por trás de cada escolha está em [`pipeline/docs/decisoes.md`](pipeline/docs/decisoes.md).

## Como rodar

O repositório não traz dados. A etapa 01 baixa os PDFs direto do site público da PJF, então qualquer pessoa reproduz o banco do zero.

```bash
git clone https://github.com/Oceanthief/ranking-corridas-jf.git
cd ranking-corridas-jf/pipeline

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

python executar_tudo.py            # pipeline completo (1ª vez: baixa ~400 PDFs)
python executar_tudo.py --desde 3  # só modelagem em diante (~1 min)
```

Rode sempre de dentro de `pipeline/`. Todos os scripts leem e gravam em `./dados`.

### Atualização incremental

A cada prova nova publicada pela PJF, basta rodar `python executar_tudo.py` de novo:

| Etapa | O que é reaproveitado |
|---|---|
| 01 | PDFs já baixados não são baixados de novo |
| 02 | PDFs já lidos vêm do cache; só os novos ou alterados são lidos |
| 03–04 | O banco é refeito com **todos** os dados, mas os IDs de prova, resultado e atleta são **mantidos** |
| 05–06 | Excel e dataset público são gerados de novo |

Proteções:
- backup automático do banco antes de cada atualização;
- banco novo montado à parte: só substitui o atual se as etapas 03 e 04 terminarem sem erro;
- trava que impede provas antigas de sumirem;
- trava que impede uma prova do site de ficar fora do banco sem explicação (erros da fonte ficam documentados em `dados/excecoes_catalogo.csv`);
- reconferência de resultados extraoficiais;
- relatório final do que mudou.

## Destaques técnicos

- **Extração por coordenadas.** O texto corrido do PDF junta as colunas ("SÃO JOÃO NEPOMUCENO NATIVOS"). Por isso, as colunas são separadas pela posição horizontal de cada palavra, com validação automática de contagem de linhas, sequência de posições e formato de tempo.
- **Modelagem que evita contagem dupla.** A Faixa Etária repete os atletas do Geral (99,98% dos tempos são iguais), então ela vira uma coluna, não linhas novas. Sem isso, o banco teria o dobro de atletas.
- **Identidade sem ID.** Os atletas são identificados por nome, sexo e o intervalo de ano de nascimento implícito nas faixas etárias. É isso que separa homônimos como pai e filho.
- **Qualidade rastreável.** Toda correção, descarte ou dado suspeito vai para `qualidade.csv` com o motivo. Nenhum dado é alterado em silêncio.
- **Tempo em base 60 tratado corretamente.** O cálculo é feito em segundos e a exibição em `m:ss`.
- **Privacidade por padrão.** O dataset público é pseudonimizado, com trava no código. Nomes de atletas nunca entram neste repositório.
- **Testes automatizados + CI.** Os testes do parser rodam a cada push. Um deles é de regressão: uma versão do parser foi salva com a acentuação corrompida (`º` → `Âº`) e deixou de reconhecer qualquer atleta. O cache escondia o problema, e o teste agora barra isso.

## Primeiros achados

- A participação feminina subiu de **42% (2022) para 50% (2025)**.
- O número de chegadas por ano quase triplicou entre 2022 (a partir de julho) e 2025.
- **57% dos atletas correram uma única prova** em 5 anos. Só 314 correram em todos os 5 anos.

## Limitações

- Grafias diferentes do mesmo nome não são unidas, então o nº de atletas é um teto.
- 2022 começa em julho e 2026 está em andamento.
- Equipes, Infantil e Premiação estão fora do escopo.

## Próximos passos

- [ ] Unir grafias diferentes do mesmo atleta (*fuzzy matching* com revisão humana)
- [ ] Dashboard (Power BI) com retenção, crescimento e perfil por série
- [ ] Notebook de análise publicado no Kaggle

## Estrutura

```
.
├── pipeline/
│   ├── executar_tudo.py        # orquestrador (etapas 01 a 06)
│   ├── requirements.txt
│   ├── scripts/                # 01 a 06
│   ├── docs/                   # modelo de dados e decisões
│   └── dados/                  # gerado localmente (fora do Git, exceto a curadoria:
│                               #   series_provas.csv e excecoes_catalogo.csv)
├── kaggle_dataset/             # metadados e capa do dataset público
├── tests/                      # pytest
└── .github/workflows/          # CI
```

## Fonte

Prefeitura de Juiz de Fora – Secretaria de Esporte e Lazer, *Ranking PJF de Corridas de Rua*. Projeto independente, sem vínculo com a PJF.

---

**Victor Ramos Alves de Matos** · [portfólio](https://oceanthief.github.io/victor-ramos-site/)
