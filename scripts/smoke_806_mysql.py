"""Valida las vistas #806 en MySQL desechable sin red ni volúmenes externos."""
import argparse
from pathlib import Path
import subprocess
from time import sleep
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1] / "deploy" / "mysql"
FIXTURE = """
CREATE USER 'mcp_femag_view'@'localhost' ACCOUNT LOCK;
CREATE USER 'mcp_femag_reader'@'%';
CREATE TABLE syncprojection(resource_type varchar(80),resource_uid varchar(36),payload text,source_updated_at datetime,published_at datetime);
CREATE TABLE synccursor(stream VARCHAR(32),last_synced_at DATETIME);

INSERT INTO synccursor VALUES('factory',UTC_TIMESTAMP());

INSERT INTO syncprojection VALUES ('managerial_dashboard','latest','{"period":{"start":"2026-12-01","end":"2026-12-29"},"kpis":{"orders":{"current":2}},"top_clients":[{"name":"Demo"}],"monthly_evolution":[{"period":"2026-12","partial":true}],"top_products":[{"name":"P"}]}',UTC_TIMESTAMP(),UTC_TIMESTAMP());
INSERT INTO syncprojection SELECT resource_type,'period:2026-12-01',payload,source_updated_at,published_at FROM syncprojection;
INSERT INTO syncprojection VALUES
('order','id1','{"order_uid":"id1","order_number":123,"lines":[{"line_uid":"L1","quantity":15}]}',NOW(),NOW()),
('managerial_repurchase','period:2026-12-01','{"rows":[{"client_name":"Demo"}]}',NOW(),NOW()),
('managerial_daily','2026-12-29','{"as_of":"2026-12-29","risk":{"balance":25},"alerts":[{"product_id":3}]}',NOW(),NOW()),
('managerial_daily_risk','2026-12-29:0','{"as_of":"2026-12-29","rows":[{"client_id":1,"balance":25}]}',NOW(),NOW()),
('managerial_daily_products','2026-12-29:0','{"as_of":"2026-12-29","rows":[{"client_id":1,"product_id":3}]}',NOW(),NOW());
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wsl", action="store_true", help="Usar Docker de WSL")
    args = parser.parse_args()
    docker = (["wsl.exe", "--"] if args.wsl else []) + ["docker"]
    name = "femag806-" + uuid4().hex[:12]

    def run(*command, sql=None, check=True):
        return subprocess.run(
            [*docker, *command], input=sql, text=True, capture_output=True, check=check,
            timeout=90,
        )

    def query(sql, user="root", check=True):
        result = run("exec", "-i", name, "mysql", "-BN", "-u" + user, "femag_web",
                     sql=sql, check=False)
        if check and result.returncode:
            raise RuntimeError(result.stderr)
        return result

    run("run", "-d", "--rm", "--network", "none", "--name", name,
        "-e", "MYSQL_DATABASE=femag_web", "-e", "MYSQL_ALLOW_EMPTY_PASSWORD=yes",
        "mysql:8.4")
    try:
        for _ in range(60):
            # Esperar al proceso definitivo, no al servidor de inicialización.
            if run("exec", name, "cat", "/proc/1/comm", check=False).stdout.strip() == "mysqld":
                if not query("SELECT 1", check=False).returncode:
                    break
            sleep(1)
        else:
            raise RuntimeError("MySQL no disponible")
        query(FIXTURE)
        for step in ("definer", "views", "daily", "reader"):
            query((ROOT / f"806_{step}.sql").read_text(encoding="utf-8"))
        reader = "mcp_femag_reader"
        views = query("SHOW FULL TABLES WHERE Table_type='VIEW'", reader).stdout.splitlines()
        assert len(views) == 13, views
        for line in views:
            view = line.split()[0]
            expected = 4 if view == "mcp_estado_sincronizacion" else 1
            assert int(query(f"SELECT COUNT(*) FROM {view}", reader).stdout) == expected, view
        assert float(query("SELECT saldo FROM mcp_cartera_diaria", reader).stdout) == 25
        assert int(query("SELECT ordenes FROM mcp_tablero", reader).stdout) == 2
        query("UPDATE synccursor SET last_synced_at=UTC_TIMESTAMP()-INTERVAL 12 MINUTE")
        assert query("SELECT estado FROM mcp_estado_sincronizacion WHERE recurso='order'",
                     reader).stdout.strip() == "atrasado"
        for table in ("syncprojection", "synccursor"):
            denied = query(f"SELECT 1 FROM {table} LIMIT 0", reader, check=False)
            assert denied.returncode and "1142" in denied.stderr, denied
        query((ROOT / "806_rollback.sql").read_text(encoding="utf-8"))
        assert int(query("SELECT COUNT(*) FROM mcp_tablero", reader).stdout) == 1
        print("OK: 13 vistas, corte unico, atraso, aislamiento y retiro de vistas nuevas.")
    finally:
        run("rm", "-f", name, check=False)


if __name__ == "__main__":
    main()
