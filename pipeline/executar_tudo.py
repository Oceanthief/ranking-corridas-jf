"""
Roda o pipeline completo do Ranking PJF, na ordem, parando no primeiro erro.

Uso (dentro da pasta pipeline/):
    python executar_tudo.py                      -> atualização normal (etapas 01 a 06)
    python executar_tudo.py --desde 3            -> pula download e leitura dos PDFs
    python executar_tudo.py --verificar-pdfs     -> confere se a PJF trocou algum PDF antigo
    python executar_tudo.py --permitir-remocao   -> aceita que provas saiam do banco (raro)

Atualização incremental:
  - 01 só baixa PDFs novos; 02 só lê PDFs novos ou alterados (cache).
  - 03 e 04 reconstroem o banco com TODOS os dados, mas mantendo os mesmos IDs.
  - Antes de mexer no banco, é feito um backup em dados/backups/ (guarda os 5 últimos).
  - No fim, um relatório mostra o que mudou em relação à execução anterior.
"""
import argparse
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
DADOS = RAIZ / "dados"
BANCO = DADOS / "ranking_pjf.duckdb"
BACKUPS = DADOS / "backups"
MANTER_BACKUPS = 5

ETAPAS = [
    (1, "01_catalogo_download.py", "Catálogo e download dos PDFs"),
    (2, "02_parser_pdf.py", "Extração dos PDFs"),
    (3, "03_modelagem_duckdb.py", "Limpeza e modelagem (DuckDB)"),
    (4, "04_atletas.py", "Identificação de atletas"),
    (5, "05_exportar_excel.py", "Planilha Excel"),
    (6, "06_exportar_kaggle.py", "Dataset público (Kaggle)"),
]

parser = argparse.ArgumentParser()
parser.add_argument("--desde", type=int, default=1, help="número da etapa inicial")
parser.add_argument("--verificar-pdfs", action="store_true", help="repassa --verificar à etapa 1")
parser.add_argument("--permitir-remocao", action="store_true", help="repassa à etapa 3")
parser.add_argument("--reler-pdfs", action="store_true", help="ignora o cache da etapa 2")
args = parser.parse_args()

EXTRAS = {1: ["--verificar"] if args.verificar_pdfs else [],
          2: ["--reler"] if args.reler_pdfs else [],
          3: ["--permitir-remocao"] if args.permitir_remocao else []}


def fazer_backup():
    """Copia o banco, os registros de IDs e a curadoria de séries antes de alterar."""
    if not BANCO.exists():
        return None
    destino = BACKUPS / datetime.now().strftime("%Y%m%d_%H%M%S")
    destino.mkdir(parents=True)
    shutil.copy2(BANCO, destino / BANCO.name)
    if (DADOS / "ids").exists():
        shutil.copytree(DADOS / "ids", destino / "ids")
    if (DADOS / "series_provas.csv").exists():
        shutil.copy2(DADOS / "series_provas.csv", destino / "series_provas.csv")
    for antigo in sorted(BACKUPS.iterdir())[:-MANTER_BACKUPS]:
        shutil.rmtree(antigo, ignore_errors=True)
    print(f"Backup salvo em {destino.relative_to(RAIZ)}")
    return destino


def resumo(banco: Path):
    import duckdb
    with duckdb.connect(str(banco), read_only=True) as con:
        tabelas = {t[0] for t in con.sql("SHOW TABLES").fetchall()}
        r = {"provas": con.sql("SELECT count(*) FROM dim_prova").fetchone()[0],
             "resultados": con.sql("SELECT count(*) FROM fato_resultado").fetchone()[0]}
        if "dim_atleta" in tabelas:
            r["atletas"] = con.sql("SELECT count(*) FROM dim_atleta").fetchone()[0]
        r["lista"] = con.sql("SELECT prova_id, ano, prova_nome, distancia_km, status FROM dim_prova").df()
    return r


def relatorio(backup: Path):
    antes, depois = resumo(backup / BANCO.name), resumo(BANCO)
    print(f"\n{'=' * 60}\nO QUE MUDOU NESTA ATUALIZAÇÃO\n{'=' * 60}")
    for k in ("provas", "resultados", "atletas"):
        if k in antes and k in depois:
            print(f"  {k:<11} {antes[k]:>7,} -> {depois[k]:>7,}  ({depois[k] - antes[k]:+,})")
    a, d = antes["lista"], depois["lista"]
    novas = d[~d["prova_id"].isin(a["prova_id"])]
    if len(novas):
        print("\n  Provas novas:")
        print(novas.to_string(index=False))
    status = a.merge(d, on="prova_id", suffixes=("_antes", "_agora"))
    status = status[status["status_antes"] != status["status_agora"]]
    if len(status):
        print("\n  Provas que mudaram de status (ex.: extraoficial -> oficial):")
        print(status[["prova_id", "prova_nome_agora", "status_antes", "status_agora"]].to_string(index=False))
    if not len(novas) and not len(status) and antes["resultados"] == depois["resultados"]:
        print("\n  Nenhuma mudança: o site não tinha provas novas.")


inicio_total = time.time()
backup = None
for n, script, descricao in ETAPAS:
    if n < args.desde:
        continue
    if n == 3 and backup is None:
        backup = fazer_backup()
    print(f"\n{'=' * 60}\n[{n}/6] {descricao}\n{'=' * 60}", flush=True)
    inicio = time.time()
    # cwd = pipeline/: todos os scripts leem e gravam em ./dados
    retorno = subprocess.run([sys.executable, str(RAIZ / "scripts" / script), *EXTRAS.get(n, [])], cwd=RAIZ)
    if retorno.returncode != 0:
        print(f"\n❌ Etapa {n} falhou. Corrija e rode: python executar_tudo.py --desde {n}")
        if backup and n >= 3:
            print(f"   O banco anterior está salvo em {backup.relative_to(RAIZ)} "
                  f"(copie os arquivos de volta para dados/ se precisar desfazer).")
        sys.exit(retorno.returncode)
    print(f"✅ {descricao} em {time.time() - inicio:.0f}s")

if backup:
    relatorio(backup)
print(f"\nPipeline concluído em {(time.time() - inicio_total) / 60:.1f} min")
