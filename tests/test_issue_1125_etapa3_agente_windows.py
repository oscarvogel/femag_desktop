"""Etapa C del agente comercial (#1125): EXE de consola, instalador y tarea.

El agente comercial corre en la fabrica como tarea programada de Windows, sin
Python ni ventanas. Estas pruebas cubren:

- la carga del env de produccion (``commercial_agent.env``) y el log a archivo;
- el comando ``init-schema`` que usa el instalador para crear las tablas
  propias del agente;
- el contrato del instalador Inno Setup y del script que registra la tarea;
- que la configuracion que escribe el script es exactamente la que lee el
  agente (``_load_config`` + ``CommercialAgentSettings.from_env``).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "installer" / "FEMAG_Commercial_Agent.spec"
INSTALLER = ROOT / "installer" / "FEMAG_Commercial_Agent.iss"
ENV_EXAMPLE = ROOT / "installer" / "commercial_agent.env.example"
INSTALL_SCRIPT = ROOT / "scripts" / "instalar_commercial_agent.ps1"
BUILD_SCRIPT = ROOT / "scripts" / "build_commercial_agent_installer.ps1"

WINDOWS_ONLY = pytest.mark.skipif(
    os.name != "nt", reason="El instalador es de Windows."
)

# AppId de los otros instaladores: el del agente comercial tiene que ser propio.
SYNC_AGENT_APPID = "DE6BFB36-7EBD-422E-9A43-DE1ACDC04675"
WEBAPP_APPID = "3803817A-0DE7-46CD-81FA-2E72FCFFA676"


@pytest.fixture(autouse=True)
def _restore_environment():
    """load_dotenv modifica os.environ: no dejar que se filtre a otros tests."""
    before = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(before)


def _powershell_parse_errors(script: Path) -> str:
    command = (
        "$t=$null; $e=$null; "
        "[System.Management.Automation.Language.Parser]::ParseFile("
        f"'{script}',[ref]$t,[ref]$e) | Out-Null; "
        "if ($e.Count -gt 0) { $e | ForEach-Object { $_.Message }; exit 1 }"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    return completed.returncode, completed.stdout + completed.stderr


def _write_agent_env(path: Path, **overrides: str) -> Path:
    values = {
        "FEMAG_COMMERCIAL_AGENT_COMPANY_KEY": "femag",
        "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID": "femag-dante-pilot",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL": "https://gateway.example",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY": "clave-gateway",
        "FEMAG_COMMERCIAL_AGENT_AI_PROVIDER": "minimax",
        "FEMAG_COMMERCIAL_AGENT_AI_API_KEY": "clave-ia",
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE": "off",
        "FEMAG_COMMERCIAL_AGENT_ALLOWLIST": "5493743667526",
    }
    values.update(overrides)
    lines = [f"{key}={value}" for key, value in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_webapp_env(path: Path) -> Path:
    path.write_text(
        "DB_HOST=10.0.0.5\n"
        "DB_PORT=3306\n"
        "DB_NAME=femag_fabrica\n"
        "DB_USER=femag_webapp\n"
        "DB_PASSWORD=clave-webapp\n",
        encoding="utf-8",
    )
    return path


def _run_installer(
    tmp_path: Path,
    *extra: str,
    agent_env: dict | None = None,
    webapp: bool = True,
    stub_exe: bool = False,
    skip_schema: bool = True,
) -> subprocess.CompletedProcess:
    install_root = tmp_path / "commercial"
    install_root.mkdir(parents=True, exist_ok=True)
    exe = install_root / "FEMAG Commercial Agent.exe"
    if stub_exe:
        code = tmp_path / "stub.cs"
        code.write_text(
            "using System;\n"
            "using System.IO;\n"
            "public class Stub {\n"
            "    public static int Main(string[] args) {\n"
            "        var dir = AppDomain.CurrentDomain.BaseDirectory;\n"
            "        var envFile = Environment.GetEnvironmentVariable(\"FEMAG_COMMERCIAL_AGENT_ENV_FILE\") ?? \"\";\n"
            "        var user = \"\";\n"
            "        var pass = \"\";\n"
            "        if (envFile != \"\" && File.Exists(envFile)) {\n"
            "            foreach (var line in File.ReadAllLines(envFile)) {\n"
            "                if (line.StartsWith(\"DB_USER=\")) user = line.Substring(8);\n"
            "                if (line.StartsWith(\"DB_PASSWORD=\")) pass = line.Substring(12);\n"
            "            }\n"
            "        }\n"
            "        var lines = new[] {\n"
            "            \"args=\" + string.Join(\" \", args),\n"
            "            \"DB_USER=\" + user,\n"
            "            \"DB_PASSWORD=\" + pass,\n"
            "            \"FEMAG_COMMERCIAL_AGENT_ENV_FILE=\" + envFile,\n"
            "            \"FEMAG_ENV_FILE=\" + (Environment.GetEnvironmentVariable(\"FEMAG_ENV_FILE\") ?? \"\"),\n"
            "        };\n"
            "        File.WriteAllLines(Path.Combine(dir, \"stub-out.txt\"), lines);\n"
            "        return 0;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        compiled = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Add-Type -TypeDefinition (Get-Content -Raw -LiteralPath "
                f"'{code}') -OutputAssembly '{exe}' -OutputType ConsoleApplication",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert compiled.returncode == 0, compiled.stdout + compiled.stderr
        assert exe.exists(), "No se pudo compilar el exe de prueba."
    else:
        exe.write_bytes(b"stub")

    config_path = tmp_path / "commercial_agent.env"
    webapp_path = tmp_path / "webapp.env"
    if webapp:
        _write_webapp_env(webapp_path)

    agent_source = None
    if agent_env is not None:
        agent_source = _write_agent_env(tmp_path / "agent-source.env", **agent_env)
    elif not config_path.exists():
        agent_source = _write_agent_env(tmp_path / "agent-source.env")

    command = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(INSTALL_SCRIPT),
        "-InstallRoot",
        str(install_root),
        "-ConfigPath",
        str(config_path),
        "-WebappEnvPath",
        str(webapp_path),
        "-SkipTask",
    ]
    if skip_schema:
        command.append("-SkipSchemaInit")
    if agent_source is not None:
        command += ["-AgentEnvSource", str(agent_source)]
    command += list(extra)

    return subprocess.run(
        command,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )


# --- Carga de configuracion, log y comando init-schema -----------------------


def test_agent_loads_configured_env_file(monkeypatch, tmp_path):
    from app.jobs.commercial_agent import _load_config

    config = _write_agent_env(tmp_path / "commercial_agent.env")
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(config))
    monkeypatch.delenv("FEMAG_ENV_FILE", raising=False)
    monkeypatch.delenv("FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL", raising=False)
    monkeypatch.delenv("FEMAG_COMMERCIAL_AGENT_SEND_MODE", raising=False)

    assert _load_config() == config
    assert (
        os.environ["FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL"]
        == "https://gateway.example"
    )
    assert os.environ["FEMAG_ENV_FILE"] == str(config)
    assert os.environ["FEMAG_COMMERCIAL_AGENT_ENV_FILE"] == str(config)


def test_agent_fails_if_configured_env_file_is_missing(monkeypatch, tmp_path):
    from app.jobs.commercial_agent import _load_config

    missing = tmp_path / "no-existe.env"
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(missing))

    with pytest.raises(SystemExit):
        _load_config()


def test_agent_logging_writes_to_configured_file(monkeypatch, tmp_path):
    import logging

    from app.jobs import commercial_agent

    log_file = tmp_path / "logs" / "commercial_agent.log"
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_LOG_FILE", str(log_file))

    commercial_agent._configure_logging()
    log = logging.getLogger("femag.commercial_agent")
    log.info("prueba de log del agente")
    for handler in logging.getLogger().handlers:
        handler.flush()
        if hasattr(handler, "close"):
            handler.close()
    logging.getLogger().handlers.clear()

    assert log_file.exists()
    assert "prueba de log del agente" in log_file.read_text(encoding="utf-8")


def test_agent_main_routes_init_schema(monkeypatch, capsys):
    from app.jobs import commercial_agent

    called = []
    monkeypatch.setattr(commercial_agent, "_load_config", lambda: None)
    monkeypatch.setattr(commercial_agent, "_configure_logging", lambda: None)
    monkeypatch.setattr(
        commercial_agent,
        "run_init_schema",
        lambda: called.append(True) or {"estado": "ok"},
    )

    assert commercial_agent.main(["init-schema"]) == 0
    assert called == [True]
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"estado": "ok"}


def test_run_init_schema_opens_a_write_connection_and_closes_it(monkeypatch):
    from app.jobs import commercial_agent

    calls = {}

    class _FakeDatabase:
        closed = False

        def close(self):
            self.closed = True

    fake = _FakeDatabase()

    def _fake_connect(*, write):
        calls["write"] = write
        return fake

    monkeypatch.setattr(commercial_agent, "_connect", _fake_connect)

    payload = commercial_agent.run_init_schema()

    assert payload == {"estado": "ok"}
    assert calls["write"] is True
    assert fake.closed is True


def test_agent_main_reports_errors_to_stderr_with_exit_code_1(monkeypatch, capsys):
    from app.jobs import commercial_agent

    monkeypatch.setattr(commercial_agent, "_load_config", lambda: None)
    monkeypatch.setattr(commercial_agent, "_configure_logging", lambda: None)
    monkeypatch.setattr(
        commercial_agent,
        "run_agenda",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("base caida")),
    )

    assert commercial_agent.main(["agenda"]) == 1
    captured = capsys.readouterr()
    assert "ERROR" in captured.err
    assert "base caida" in captured.err
    assert captured.out == ""


# --- Contrato de spec, instalador, scripts y CI ------------------------------


def test_spec_is_a_console_exe_without_pyqt():
    content = SPEC.read_text(encoding="utf-8")

    assert "../app/jobs/commercial_agent.py" in content
    assert 'name="FEMAG Commercial Agent"' in content
    assert "console=True" in content
    assert '"PyQt5"' in content
    assert '"pymysql"' in content
    assert '"dotenv"' in content


def test_installer_is_inno_setup_with_own_appid_and_admin():
    content = INSTALLER.read_text(encoding="utf-8")

    assert "PrivilegesRequired=admin" in content
    assert SYNC_AGENT_APPID not in content
    assert WEBAPP_APPID not in content
    assert "AppId={{" in content
    assert "FEMAG Commercial Agent" in content
    assert r"DefaultDirName=C:\FEMAG\commercial" in content
    assert "OutputBaseFilename=FEMAG_Commercial_Agent_Setup" in content


def test_installer_does_not_put_the_mysql_password_in_the_command_line():
    content = INSTALLER.read_text(encoding="utf-8")

    assert "femag-commercial-params.txt" in content
    assert "-ParamsFile" in content
    assert "InitDbPassword=" in content
    run_lines = [
        line
        for line in content.splitlines()
        if line.startswith("Filename:") and "instalar_commercial_agent" in line
    ]
    assert run_lines, "El instalador tiene que llamar al script de instalacion."
    for line in run_lines:
        assert "InitDbPassword" not in line, line
        assert "-RunCycle" not in line, line


def test_installer_prepares_params_before_run_and_cleans_them():
    content = INSTALLER.read_text(encoding="utf-8")

    assert "function PrepareToInstall" in content
    prepare = content.split("function PrepareToInstall", 1)[1].split(
        "procedure CurStepChanged", 1
    )[0]
    assert "femag-commercial-params.txt" in prepare
    assert "SaveStringsToUTF8File" in prepare
    assert '-ParamsFile ""{tmp}\\femag-commercial-params.txt""' in content
    assert "DeleteFile(ParamsFile)" in content


def test_installer_uninstall_unregisters_the_scheduled_task():
    content = INSTALLER.read_text(encoding="utf-8")

    assert "Unregister-ScheduledTask" in content
    assert "FEMAG Commercial Agent" in content
    assert "RunOnceId:" in content


def test_install_and_build_scripts_have_bom_for_powershell_5_1():
    for script in (INSTALL_SCRIPT, BUILD_SCRIPT):
        assert script.exists(), script
        raw = script.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), (
            f"{script.name} necesita BOM UTF-8 para PowerShell 5.1."
        )


@WINDOWS_ONLY
@pytest.mark.parametrize("script", [INSTALL_SCRIPT, BUILD_SCRIPT])
def test_scripts_parse_in_powershell_5_1(script):
    code, output = _powershell_parse_errors(script)
    assert code == 0, output


def test_build_script_compiles_the_agent_spec_and_installer():
    content = BUILD_SCRIPT.read_text(encoding="utf-8-sig")

    assert r"installer\FEMAG_Commercial_Agent.spec" in content
    assert r"installer\FEMAG_Commercial_Agent.iss" in content
    assert "FEMAG Commercial Agent" in content
    assert "FEMAG_Commercial_Agent_Setup" in content


def test_env_example_is_safe_by_default():
    content = ENV_EXAMPLE.read_text(encoding="utf-8")

    for key in (
        "FEMAG_COMMERCIAL_AGENT_COMPANY_KEY",
        "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY",
        "FEMAG_COMMERCIAL_AGENT_AI_PROVIDER",
        "FEMAG_COMMERCIAL_AGENT_AI_API_KEY",
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE",
        "FEMAG_COMMERCIAL_AGENT_ALLOWLIST",
        "FEMAG_COMMERCIAL_AGENT_LOG_FILE",
    ):
        assert key in content, key
    assert "FEMAG_COMMERCIAL_AGENT_SEND_MODE=off" in content
    # Sin secretos cargados en el ejemplo.
    assert "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY=\n" in content
    assert "FEMAG_COMMERCIAL_AGENT_AI_API_KEY=\n" in content
    assert "FEMAG_COMMERCIAL_AGENT_ALLOWLIST=\n" in content


def test_the_ci_builds_smokes_and_packages_the_agent():
    content = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )

    assert r"installer\FEMAG_Commercial_Agent.spec" in content
    assert "FEMAG Commercial Agent.exe" in content
    assert r"installer\FEMAG_Commercial_Agent.iss" in content
    assert "FEMAG_Commercial_Agent_Setup.exe" in content


# --- Instalacion real en Windows --------------------------------------------


@WINDOWS_ONLY
def test_install_script_writes_the_configuration_the_agent_reads(
    tmp_path, monkeypatch
):
    completed = _run_installer(tmp_path)

    assert completed.returncode == 0, completed.stdout + completed.stderr

    config_path = tmp_path / "commercial_agent.env"
    raw = config_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "El env se escribe UTF-8 sin BOM."
    config = raw.decode("utf-8")
    assert "DB_HOST=10.0.0.5" in config
    assert "DB_NAME=femag_fabrica" in config
    assert "DB_USER=femag_webapp" in config
    assert "DB_PASSWORD=clave-webapp" in config
    assert "FEMAG_DB_ENGINE=mysql" in config
    assert "FEMAG_SECURE_CONFIG=0" in config
    assert "FEMAG_DEMO=0" in config
    assert "APP_ENV=production" in config
    assert f"FEMAG_ENV_FILE={config_path}" in config
    assert f"FEMAG_COMMERCIAL_AGENT_ENV_FILE={config_path}" in config
    assert "FEMAG_COMMERCIAL_AGENT_SEND_MODE=off" in config
    assert "FEMAG_COMMERCIAL_AGENT_LOG_FILE=" in config

    # El archivo que escribe el instalador es el que lee el agente.
    from app.jobs.commercial_agent import _load_config
    from app.services.commercial_agent_context import CommercialAgentSettings

    for key in (
        "FEMAG_ENV_FILE",
        "FEMAG_COMMERCIAL_AGENT_ENV_FILE",
        "FEMAG_COMMERCIAL_AGENT_INSTANCE_ID",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL",
        "FEMAG_COMMERCIAL_AGENT_GATEWAY_API_KEY",
        "FEMAG_COMMERCIAL_AGENT_AI_API_KEY",
        "FEMAG_COMMERCIAL_AGENT_SEND_MODE",
        "FEMAG_COMMERCIAL_AGENT_ALLOWLIST",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FEMAG_COMMERCIAL_AGENT_ENV_FILE", str(config_path))

    assert _load_config() == config_path
    settings = CommercialAgentSettings.from_env()
    assert settings.instance_id == "femag-dante-pilot"
    assert settings.gateway_base_url == "https://gateway.example"
    assert settings.gateway_api_key == "clave-gateway"
    assert settings.send_mode == "off"
    assert settings.allowlist == ("5493743667526",)
    assert settings.gateway_enabled is True


@WINDOWS_ONLY
def test_install_script_rejects_missing_agent_keys(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={
            "FEMAG_COMMERCIAL_AGENT_AI_API_KEY": "",
        },
    )

    assert completed.returncode != 0
    output = completed.stdout + completed.stderr
    assert "FEMAG_COMMERCIAL_AGENT_AI_API_KEY" in output
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_rejects_unknown_send_mode(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={"FEMAG_COMMERCIAL_AGENT_SEND_MODE": "live"},
    )

    assert completed.returncode != 0
    output = completed.stdout + completed.stderr
    assert "SEND_MODE" in output
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_requires_https_gateway(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={
            "FEMAG_COMMERCIAL_AGENT_GATEWAY_BASE_URL": "http://gateway.example",
        },
    )

    assert completed.returncode != 0
    assert "HTTPS" in completed.stdout + completed.stderr
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_allows_empty_allowlist_with_pilot_source_db(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={
            "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE": "db",
            "FEMAG_COMMERCIAL_AGENT_ALLOWLIST": "",
        },
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    config = (tmp_path / "commercial_agent.env").read_text(encoding="utf-8")
    assert "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE=db" in config
    assert "FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED=true" in config


@WINDOWS_ONLY
@pytest.mark.parametrize(
    "agent_env",
    (
        {
            "FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE": "env",
            "FEMAG_COMMERCIAL_AGENT_ALLOWLIST": "",
        },
        {"FEMAG_COMMERCIAL_AGENT_ALLOWLIST": ""},
    ),
)
def test_install_script_requires_allowlist_when_pilot_source_is_env(
    tmp_path, agent_env
):
    completed = _run_installer(tmp_path, agent_env=agent_env)

    assert completed.returncode != 0
    assert "FEMAG_COMMERCIAL_AGENT_ALLOWLIST" in completed.stdout + completed.stderr
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_rejects_invalid_pilot_source(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={"FEMAG_COMMERCIAL_AGENT_PILOT_SOURCE": "otro"},
    )

    assert completed.returncode != 0
    assert "PILOT_SOURCE" in completed.stdout + completed.stderr
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_rejects_invalid_approval_required(tmp_path):
    completed = _run_installer(
        tmp_path,
        agent_env={"FEMAG_COMMERCIAL_AGENT_APPROVAL_REQUIRED": "quizas"},
    )

    assert completed.returncode != 0
    assert "APPROVAL_REQUIRED" in completed.stdout + completed.stderr
    assert not (tmp_path / "commercial_agent.env").exists()


@WINDOWS_ONLY
def test_install_script_requires_the_webapp_env(tmp_path):
    completed = _run_installer(tmp_path, webapp=False)

    assert completed.returncode != 0
    assert "webapp.env" in completed.stdout + completed.stderr


@WINDOWS_ONLY
def test_schema_init_uses_the_admin_credentials_only_for_that_step(tmp_path):
    params = tmp_path / "params.txt"
    params.write_text(
        "InitDbUser=root\nInitDbPassword=clave-admin\n",
        encoding="utf-8",
    )

    completed = _run_installer(
        tmp_path,
        "-ParamsFile",
        str(params),
        stub_exe=True,
        skip_schema=False,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr

    stub = (tmp_path / "commercial" / "stub-out.txt").read_text(
        encoding="utf-8"
    )
    assert "args=init-schema" in stub
    assert "DB_USER=root" in stub
    assert "DB_PASSWORD=clave-admin" in stub
    init_env = [
        line
        for line in stub.splitlines()
        if line.startswith("FEMAG_COMMERCIAL_AGENT_ENV_FILE=")
    ]
    assert init_env, stub
    assert "femag-commercial-init-" in init_env[0]
    assert not Path(init_env[0].split("=", 1)[1]).exists()

    # La configuracion definitiva conserva el usuario de la webapp.
    config = (tmp_path / "commercial_agent.env").read_text(encoding="utf-8")
    assert "DB_USER=femag_webapp" in config
    assert "DB_PASSWORD=clave-webapp" in config
    assert "clave-admin" not in config
