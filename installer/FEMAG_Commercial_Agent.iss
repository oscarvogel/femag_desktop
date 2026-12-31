; Instalador del agente comercial de FEMAG (#1125).
;
; Requiere la webapp del servidor con su webapp.env. La configuracion del
; agente (commercial_agent.env, ver commercial_agent.env.example) se copia
; junto al instalador o se pasa con:
;   FEMAG_Commercial_Agent_Setup.exe /AGENTENV=C:\ruta\commercial_agent.env
;
; El instalador pide una vez un usuario MySQL administrador para crear las
; tablas propias del agente si el usuario de la webapp no tiene permiso DDL.
; No ejecuta ningun ciclo ni envio: la tarea programada queda registrada y el
; envio arranca en off salvo que la configuracion diga otra cosa.

#define MyAppName "FEMAG Commercial Agent"
#define MyAppPublisher "Vogel Consultoria"
#ifndef MyAppVersion
  #define MyAppVersion "0000.00.00.00.00.00"
#endif

[Setup]
AppId={{7E4C2B9A-3F6D-4B21-9C8E-2A5D1F0B6C47}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName=C:\FEMAG\commercial
DefaultGroupName=FEMAG Commercial Agent
DisableProgramGroupPage=yes
OutputDir=output
OutputBaseFilename=FEMAG_Commercial_Agent_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
UninstallDisplayName={#MyAppName}
Uninstallable=yes
ArchitecturesAllowed=x64compatible
PrivilegesRequired=admin
DisableDirPage=no
CloseApplications=yes
RestartApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "..\dist\FEMAG Commercial Agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\scripts\instalar_commercial_agent.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "commercial_agent.env.example"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Desinstalar FEMAG Commercial Agent"; Filename: "{uninstallexe}"

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\instalar_commercial_agent.ps1"" -InstallRoot ""{app}"" -ConfigPath ""{commonappdata}\FEMAG\commercial_agent.env"" -WebappEnvPath ""{commonappdata}\FEMAG\webapp.env"" -ParamsFile ""{tmp}\femag-commercial-params.txt"""; StatusMsg: "Instalando el agente comercial y registrando la tarea programada..."; Flags: waituntilterminated

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Unregister-ScheduledTask -TaskName 'FEMAG Commercial Agent' -Confirm:`$false -ErrorAction SilentlyContinue"""; Flags: runhidden waituntilterminated; RunOnceId: "FEMAGCommercialAgentCleanup"

[Code]
var
  DbAdminPage: TInputQueryWizardPage;
  ParamsFile: String;

procedure InitializeWizard();
begin
  DbAdminPage := CreateInputQueryPage(
    wpSelectDir,
    'MySQL administrador',
    'Solo se usa una vez para crear las tablas del agente comercial.',
    'El usuario de la webapp puede no tener permiso para crear tablas. ' +
    'Esta clave no se guarda en ningun archivo permanente.');
  DbAdminPage.Add('Usuario MySQL administrador:', False);
  DbAdminPage.Add('Clave:', True);
  DbAdminPage.Values[0] := 'root';
  DbAdminPage.Values[1] := '';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  AgentEnvParam: String;
  SourceEnv: String;
  Target: String;
  Lines: TArrayOfString;
begin
  Result := '';
  NeedsRestart := False;
  Target := ExpandConstant('{commonappdata}\FEMAG\commercial_agent.env');
  AgentEnvParam := ExpandConstant('{param:AGENTENV|}');

  if AgentEnvParam <> '' then
    SourceEnv := AgentEnvParam
  else if FileExists(ExpandConstant('{src}\commercial_agent.env')) then
    SourceEnv := ExpandConstant('{src}\commercial_agent.env')
  else
    SourceEnv := '';

  if SourceEnv <> '' then
  begin
    if not FileExists(SourceEnv) then
    begin
      Result := 'No existe el archivo de configuracion: ' + SourceEnv;
      exit;
    end;
    ForceDirectories(ExtractFileDir(Target));
    if not CopyFile(SourceEnv, Target, False) then
    begin
      Result := 'No se pudo copiar ' + SourceEnv + ' a ' + Target;
      exit;
    end;
  end;

  if not FileExists(Target) then
  begin
    Result := 'Falta ' + Target + '. Copie commercial_agent.env junto al instalador.';
    exit;
  end;
  if not FileExists(ExpandConstant('{commonappdata}\FEMAG\webapp.env')) then
  begin
    Result := 'Falta C:\ProgramData\FEMAG\webapp.env. Instale primero el servidor de la webapp.';
    exit;
  end;

  ParamsFile := ExpandConstant('{tmp}\femag-commercial-params.txt');
  SetArrayLength(Lines, 3);
  Lines[0] := '# Datos para crear las tablas del agente comercial';
  Lines[1] := 'InitDbUser=' + Trim(DbAdminPage.Values[0]);
  Lines[2] := 'InitDbPassword=' + DbAdminPage.Values[1];
  if not SaveStringsToUTF8File(ParamsFile, Lines, False) then
  begin
    Result := 'No se pudo escribir el archivo temporal de instalacion.';
    exit;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
  begin
    if ParamsFile <> '' then
      DeleteFile(ParamsFile);
  end;
end;
