"""
Roda o pipeline completo do Ranking PJF, na ordem, parando no primeiro erro.

Uso (dentro da pasta pipeline/):
    python executar_tudo.py                      -> atualização normal (etapas 01 a 06)
    python executar_tudo.py --desde 3            -> pula download e leitura dos PDFs
    python executar_tudo.py --verificar-pdfs     -> confere se a PJF trocou algum PDF antigo
    python executar_tudo.py --permitir-remocao   -> aceita que provas saiam do banco (raro)
    python executar_tudo.py --reler-pdfs         -> ignora o cache da etapa 2

Atualização incremental:
  - 01 só baixa PDFs novos; 02 só lê PDFs novos ou alterados (cache).
  - 03 e 04 reconstroem o banco com TODOS os dados, mas mantendo os mesmos IDs.
  - O banco novo é montado à parte (dados/ranking_pjf.novo.duckdb) e só entra no lugar do
    atual depois que o 03 e o 04 terminam sem erro. Se algo falhar, o banco atual fica intacto.
  - Antes, é feito um backup em dados/backups/ (guarda os 5 últimos).
  - No fim, um relatório mostra o que mudou em relação à execução anterior.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
DADOS = RAIZ / "dados"
BANCO = DADOS / "ranking_pjf.duckdb"
BANCO_NOVO = DADOS / "ranking_pjf.novo.duckdb"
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
MONTAM_BANCO = (3, 4)  # etapas que gravam no banco novo; depois da última, ele substitui o atual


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


def valor(con, sql):
    """Primeira coluna da primeira linha. fetchall(), e não fetchone(): no DuckDB 2.0,
    sql(...).fetchone() não existe e execute(...).fetchone() deixa o resultado pela
    metade, travando a consulta seguinte na mesma conexão."""
    return con.execute(sql).fetchall()[0][0]


def resumo(banco: Path):
    import duckdb
    with duckdb.connect(str(banco), read_only=True) as con:
        tabelas = {t[0] for t in con.execute("SHOW TABLES").fetchall()}
        r = {"provas": valor(con, "SELECT count(*) FROM dim_prova"),
             "resultados": valor(con, "SELECT count(*) FROM fato_resultado")}
        if "dim_atleta" in tabelas:
            r["atletas"] = valor(con, "SELECT count(*) FROM dim_atleta")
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


def wal(banco: Path) -> Path:
    """Arquivo de log do DuckDB que fica ao lado do banco quando ele não foi fechado direito."""
    return banco.with_name(banco.name + ".wal")


def trocar_banco(novo: Path, banco: Path):
    """Põe o banco novo no lugar do atual de uma vez só (os.replace não deixa meio-termo)."""
    try:
        # um .wal que sobrou do banco antigo seria aplicado ao novo na próxima abertura
        wal(banco).unlink(missing_ok=True)
        os.replace(novo, banco)
    except PermissionError:
        raise SystemExit(
            f"\n❌ Não consegui substituir {banco.name}: ele está aberto em outro programa "
            f"(DBeaver, Power BI, um notebook...). O banco novo está pronto em {novo.name}.\n"
            "   Feche o programa e rode: python executar_tudo.py --desde 3")
    print(f"Banco atualizado: {banco.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--desde", type=int, default=1, help="número da etapa inicial")
    parser.add_argument("--verificar-pdfs", action="store_true", help="repassa --verificar à etapa 1")
    parser.add_argument("--permitir-remocao", action="store_true", help="repassa à etapa 3")
    parser.add_argument("--reler-pdfs", action="store_true", help="ignora o cache da etapa 2")
    args = parser.parse_args()

    extras = {1: ["--verificar"] if args.verificar_pdfs else [],
              2: ["--reler"] if args.reler_pdfs else [],
              3: ["--permitir-remocao"] if args.permitir_remocao else []}

    env = dict(os.environ)
    if args.desde <= MONTAM_BANCO[-1]:
        if args.desde == MONTAM_BANCO[-1]:
            # o 04 sozinho só refaz as tabelas de atletas: continua o banco que o 03 montou
            # (se uma execução anterior parou no 04) ou parte de uma cópia do atual
            if BANCO_NOVO.exists():
                print(f"Continuando o banco montado na execução anterior ({BANCO_NOVO.name}).")
            elif BANCO.exists():
                shutil.copy2(BANCO, BANCO_NOVO)
            else:
                raise SystemExit("Não há banco ainda. Rode a partir da etapa 3.")
        else:
            for arq in (BANCO_NOVO, wal(BANCO_NOVO)):
                arq.unlink(missing_ok=True)  # sobra de uma execução que falhou
        env["RANKING_BANCO_DESTINO"] = str(BANCO_NOVO)

    inicio_total = time.time()
    backup = None
    for n, script, descricao in ETAPAS:
        if n < args.desde:
            continue
        if n in MONTAM_BANCO and backup is None:
            backup = fazer_backup()
        print(f"\n{'=' * 60}\n[{n}/6] {descricao}\n{'=' * 60}", flush=True)
        inicio = time.time()
        # cwd = pipeline/: todos os scripts leem e gravam em ./dados
        retorno = subprocess.run([sys.executable, str(RAIZ / "scripts" / script), *extras.get(n, [])],
                                 cwd=RAIZ, env=env)
        if retorno.returncode != 0:
            print(f"\n❌ Etapa {n} falhou. Corrija e rode: python executar_tudo.py --desde {n}")
            if n in MONTAM_BANCO:
                print(f"   O banco atual NÃO foi alterado: o novo estava sendo montado à parte "
                      f"({BANCO_NOVO.name}).")
            sys.exit(retorno.returncode)
        print(f"✅ {descricao} em {time.time() - inicio:.0f}s")
        if n == MONTAM_BANCO[-1]:
            trocar_banco(BANCO_NOVO, BANCO)

    if backup:
        relatorio(backup)
    print(f"\nPipeline concluído em {(time.time() - inicio_total) / 60:.1f} min")


if __name__ == "__main__":
    main()
