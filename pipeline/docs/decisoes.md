# Registro de decisões

Cada decisão registra o **contexto**, o que foi decidido, a **alternativa descartada** e a **consequência**. Várias delas nasceram de erros encontrados nas validações. Esses erros estão registrados aqui de propósito.

---

### D1 — Separar coleta (raw) de processamento
**Contexto:** o parsing de PDF é a parte que mais quebra, e o site da PJF bloqueia acesso automatizado em excesso.
**Decisão:** os PDFs são baixados uma vez para `dados/raw/` e nunca alterados. Todas as etapas seguintes leem dessa camada.
**Alternativa descartada:** baixar e processar no mesmo passo. Cada ajuste no parser exigiria baixar ~400 PDFs de novo.
**Consequência:** o parser pode ser reprocessado quantas vezes for preciso, sem tocar no site.

### D2 — Extrair pela posição das palavras, não pelo texto
**Contexto:** o texto corrido do PDF junta as colunas ("SÃO JOÃO NEPOMUCENO NATIVOS": onde termina a cidade?).
**Decisão:** agrupar palavras próximas em blocos e atribuir cada bloco à coluna cujo cabeçalho está mais próximo na horizontal.
**Validação:** contagem de linhas idêntica aos PDFs (ex.: 233/233, 245/245), posições sequenciais e formato de tempo.
**Erro encontrado no caminho:** o cabeçalho "34º RANKING…", repetido em cada página, era lido como a atleta da 34ª posição. Foi detectado pela checagem de posições sequenciais.

### D3 — Faixa Etária vira coluna, não linhas
**Contexto:** cruzando Geral e Faixa Etária pelo nº de peito, **48.696 atletas aparecem nos dois, com o mesmo tempo em 99,98%** dos casos.
**Decisão:** o Geral é a base. A faixa etária é incorporada como `faixa_min`, `faixa_max` e `posicao_faixa`.
**Alternativa descartada:** empilhar as duas classificações, o que dobraria a contagem de atletas (97 mil linhas em vez de 48 mil) e distorceria médias.
**Consequência:** 543 atletas do Geral ficaram sem faixa (sem correspondência). Estão mantidos e registrados em `qualidade.csv`.

### D4 — PCD como linhas próprias
**Contexto:** só 1 dos 1.801 atletas PCD aparece também no Geral.
**Decisão:** PCD é uma classificação independente e entra como linhas com `classificacao = 'PCD'`.

### D5 — OFICIAL substitui EXTRAOFICIAL
**Decisão:** quando existem as duas versões da mesma prova, a extraoficial é descartada (1.341 linhas). Quando só existe a extraoficial, ela é mantida e marcada em `status`.
**Consequência:** ao rodar o pipeline de novo depois da homologação, a prova é atualizada automaticamente.
**Ajuste (dez/2026):** a troca passou a ser feita por prova + classificação + **sexo**. Antes era só por prova + classificação: se a PJF homologasse o feminino antes do masculino, o masculino extraoficial seria descartado sem ter o oficial no lugar. Uma prova só fica `OFICIAL` quando todas as suas listas são oficiais (antes valia o status da primeira linha lida).

### D6 — Corrigir a fonte só quando inequívoco
**Decisão:** erros de digitação com uma única leitura possível são corrigidos (`1:02::37.8` → `1:02:37.8`). Casos ambíguos (`32441.5`) viram nulo. Valores impossíveis são **marcados, não corrigidos** (`pace_suspeito`).
**Motivo:** corrigir um valor ambíguo é inventar dado. Todas as correções vão para `qualidade.csv`.

### D7 — Séries de provas com curadoria manual
**Contexto:** a mesma corrida muda de nome entre anos ("CORTES VILELLA" / "CÔRTES VILLELA", "SÁUDE SUPREMA").
**Decisão:** uma regra automática **sugere** a série. A decisão final fica em `dados/series_provas.csv`, revisado por uma pessoa (`revisado = SIM`). Provas novas entram com sugestão e aviso.
**Alternativa descartada:** similaridade de texto 100% automática. Com 50 itens, a revisão manual leva 5 minutos e não erra. Um algoritmo erraria casos como Bahamas × Bahamas *Night Run*, que são eventos diferentes (ambos aconteceram em 2025).

### D8 — Identidade do atleta pela idade implícita
**Contexto:** os PDFs não têm ID nem CPF, e mesmo nome ≠ mesma pessoa ("JOÃO EXEMPLO DA SILVA" aparece nas faixas 35–39, 45–49 e 60–64).
**Decisão:** a faixa etária de cada resultado define um intervalo de ano de nascimento. Resultados com o mesmo nome (normalizado) e sexo são agrupados enquanto os intervalos forem compatíveis (tolerância de ±1 ano). Mesmo nome duas vezes na mesma prova = pessoas diferentes.
**Resultado:** 17.615 nomes → 17.787 atletas. O algoritmo separou, por exemplo, pai e filho com o mesmo nome (nascidos por volta de 1966 e 1996).
**Erro encontrado no caminho:** a primeira versão gerou 617 "homônimos". Investigando, 480 vinham de um `fillna(100)` que criava ano de nascimento falso para linhas sem faixa. Após a correção: 176.
**Limitação aceita:** grafias diferentes do mesmo nome não são unidas. O nº de atletas é um teto.
**Ajuste (dez/2026), ano de nascimento estimado:** era a mediana dos pontos médios de cada faixa. Nas faixas abertas ("80 ou mais"), o limite artificial de 100 anos (usado só para agrupar) puxava o meio para cima: 106 resultados apareciam com 87 a 94 anos. Agora a estimativa é o meio do **cruzamento** das faixas da pessoa (30–34 em 2024 e 35–39 em 2026 → nasceu entre 1989 e 1991). Quem só tem faixa aberta é estimado perto do início dela (+2 anos).

### D9 — Pace em segundos, exibição em base 60
**Contexto:** a primeira versão gravava o pace em minutos decimais (5,28). Corredores leem isso como 5:28, mas vale 5:17: erro médio de ~20 s/km.
**Decisão:** o banco guarda `pace_seg_km` (número, para cálculo) e `pace_mmss` (texto, para leitura). No Excel, tempo e pace são valores de hora com formato `m:ss`: exibem em base 60, mas continuam ordenáveis e somáveis.

### D10 — Dataset público pseudonimizado
**Contexto:** os resultados são públicos, mas republicar nomes com idade estimada, cidade e condição PCD (dado sensível pela LGPD) em uma plataforma global muda o alcance da exposição.
**Decisão:** o dataset do Kaggle não tem nome nem nº de peito, só `athlete_id`. O banco local mantém tudo.
**Consequência:** todas as análises continuam possíveis. O script 06 tem uma verificação (`assert`) que impede exportar colunas com dado pessoal direto.

### D11 — Bug de "tabela fantasma" no DuckDB
**Contexto:** `CREATE TABLE dim_prova AS SELECT * FROM dim_prova` funciona na 1ª execução. Nas seguintes, o DuckDB lê a **tabela antiga do banco** em vez do DataFrame, e grava dados velhos sem erro.
**Decisão:** registrar os DataFrames com nomes distintos (`con.register("df_dim_prova", ...)`).
**Lição:** teste sempre a **segunda** execução de um pipeline.

### D12 — Atualização incremental com IDs estáveis
**Contexto:** a cada prova nova, o pipeline refazia tudo. Um teste simulando a chegada da 14ª Corrida do Rodoviário mostrou que, com o código original, **13% dos `resultado_id` e praticamente todos os `atleta_id` mudavam**: os IDs eram gerados pela ordem das linhas (resultados) e pela ordem alfabética dos nomes (atletas). Qualquer análise, planilha ou versão do Kaggle anterior deixava de bater com a nova.
**Decisão:**
- **Checkpoints:** o 01 só baixa PDFs novos; o 02 guarda cada PDF lido em cache (`dados/processado/cache_parser/`) e só relê PDFs novos ou alterados (conferido pelo hash do arquivo).
- **Registros de IDs** em `dados/ids/`: `prova_id` pela chave ano + nome + distância; `resultado_id` pela chave prova + classificação + sexo + posição + peito + nome. Número nunca é reutilizado.
- **Herança de `atleta_id`:** após agrupar os atletas, cada grupo recebe o ID que a maioria dos seus resultados já tinha. Grupo novo ganha o próximo número.
- **Na primeira execução**, os registros são copiados do banco existente, para preservar os IDs já publicados.
**Resultado do teste:** 49/49 provas, 46.027/46.027 resultados e 46.026/46.027 atletas mantiveram o ID. A única mudança foi legítima: o dado novo uniu dois registros da mesma atleta.

### D13 — Nada some em silêncio
**Contexto:** se a página de um ano falhasse ou um PDF não fosse lido, as provas daquele ano simplesmente sumiriam do banco na atualização seguinte, sem erro.
**Decisão:**
- O catálogo do 01 é **acumulativo**: links antigos continuam nele mesmo se a página falhar ou o link sair do site (`visto_no_site = False`).
- O 03 **para** se uma prova que já estava no banco não aparece nos dados novos (liberar só com `--permitir-remocao`) e **avisa** se uma prova perdeu mais de 2% dos resultados.
- O orquestrador faz **backup** do banco, dos registros de IDs e da curadoria de séries antes de cada atualização (guarda os 5 últimos) e termina com um relatório do que mudou.
- PDFs **extraoficiais** são baixados de novo a cada execução: se a PJF publicar o oficial no mesmo link, a versão antiga vai para `dados/raw/substituidos/` e a nova é processada.

### D14 — Toda prova do site precisa chegar ao banco
**Contexto:** uma auditoria encontrou uma prova inteira fora do banco sem nenhum aviso. O site lista a 5ª Corrida do Laboratório Cortes Villela (2022), mas os 5 PDFs do link são o resultado extraoficial da VI Corrida Tecnobit Night Run (401 de 404 atletas com o mesmo tempo). O pipeline descartou certo (D5), mas em silêncio. A trava do D13 não pegava o caso, porque compara o banco com ele mesmo, não com o site.
**Decisão:**
- O 03 compara o título dentro de cada PDF com o cabeçalho do site e registra em `qualidade.csv` os que não batem ("PDF com título de outra prova").
- O 03 **para** se uma prova do site, com o PDF do Geral baixado, não gerar nenhum resultado. Erro da fonte é documentado em `dados/excecoes_catalogo.csv` (ano, prova, motivo), que é curadoria e vai para o Git. Exceção que deixou de ser necessária é avisada.
**Alternativa descartada:** só avisar. Um aviso no meio da saída do pipeline passa despercebido, e foi assim que a prova sumiu.

### D15 — Banco novo montado à parte
**Contexto:** o 03 gravava as tabelas de provas e resultados e o 04 as de atletas, no mesmo arquivo. Se o 04 falhasse, o banco ficava meio novo, meio velho: resultados novos sem atleta, invisíveis na `vw_resultados_atleta`. Além disso, o DuckDB não devolve o espaço das tabelas substituídas: o arquivo foi de 3,5 para 6,0 MiB com 4% a mais de dados.
**Decisão:** o orquestrador monta o banco num arquivo novo (`ranking_pjf.novo.duckdb`) e só o põe no lugar do atual, de uma vez (`os.replace`), depois que o 03 e o 04 terminam sem erro. Se algo falhar, o banco atual fica intacto. Rodando o 03 ou o 04 sozinhos, eles continuam gravando direto no banco atual.

### D16 — Versões das dependências com teto
**Contexto:** o `requirements.txt` só tinha piso (`duckdb>=1.0`). Uma instalação nova pegava o DuckDB 2.0, em que `sql(...).fetchone()` não existe e `execute(...).fetchone()` deixa o resultado pela metade, travando a consulta seguinte. A etapa 05 quebrava.
**Decisão:** o código usa `fetchall()` (funciona no 1.x e no 2.x, e um teste barra `fetchone` no pipeline) e o `requirements.txt` tem teto em cada dependência. O `pdfplumber` fica preso na 0.11, porque outra versão pode mudar a posição das palavras e, com ela, a leitura dos PDFs.
