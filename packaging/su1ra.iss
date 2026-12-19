#define AppName "Su1ra"
#define AppVersion "0.3.3"
#define AppPublisher "ganpat"

[Setup]
AppId={{7C3A9E12-5B44-4F8A-9A21-SU1RA0LOCAL1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=output
OutputBaseFilename=Su1ra-setup-x64
SetupIconFile=..\su1ra.ico
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesEnvironment=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "openmodellib"; Description: "Open the Ollama model library in your browser after setup (browse what to pull with /models get in-app)"; GroupDescription: "Requirements:"; Flags: unchecked
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\packaging\dist\Su1ra\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\su1ra.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\su1ra.exe"; Tasks: desktopicon

[Run]
Filename: "https://ollama.com/search"; Flags: shellexec runasoriginaluser postinstall; Tasks: openmodellib
Filename: "{app}\su1ra.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\ollama"; Check: NeedsAddOllamaPath

[Code]
function NeedsAddOllamaPath(): Boolean;
var
  OrigPath, Needle: string;
begin
  Needle := ';' + Lowercase(ExpandConstant('{app}\ollama')) + ';';
  if RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
    Result := Pos(Needle, ';' + Lowercase(OrigPath) + ';') = 0
  else
    Result := True;
end;

// Build stamp: the app's own build time (epoch seconds) is written into the
// per-user data dir at install time. updates.py compares it against the
// release asset's updated_at so a same-version rebuild still notifies.
// This Inno version has no GetUnixTime/DecodeDate — call the Win32
// GetSystemTime (UTC) through a DLL import and convert by hand.
function GetSystemTime(var Y, M, D, H, Mi, S, Ms: Word): Boolean;
  external 'GetSystemTime@kernel32.dll stdcall';

function UnixNow(): Int64;
var
  Y, M, D, H, Mi, S, Ms: Word;
  Days: Int64;
  I: Integer;
begin
  GetSystemTime(Y, M, D, H, Mi, S, Ms);
  Days := 0;
  for I := 1970 to Y - 1 do
  begin
    if ((I mod 4 = 0) and (I mod 100 <> 0)) or (I mod 400 = 0) then
      Days := Days + 366
    else
      Days := Days + 365;
  end;
  for I := 1 to M - 1 do
  begin
    case I of
      1, 3, 5, 7, 8, 10, 12: Days := Days + 31;
      4, 6, 9, 11: Days := Days + 30;
      2: if ((Y mod 4 = 0) and (Y mod 100 <> 0)) or (Y mod 400 = 0) then
           Days := Days + 29
         else
           Days := Days + 28;
    end;
  end;
  Days := Days + D - 1;
  Result := Days * 86400 + H * 3600 + Mi * 60 + S;
end;

procedure WriteBuildStamp();
var
  StampPath: string;
  Stamp: AnsiString;
  F: TFileStream;
  I: Integer;
begin
  StampPath := ExpandConstant('{userappdata}\su1ra\build-stamp');
  ForceDirectories(ExtractFileDir(StampPath));
  Stamp := AnsiString(IntToStr(UnixNow()));
  F := TFileStream.Create(StampPath, fmCreate);
  try
    for I := 1 to Length(Stamp) do
      F.WriteBuffer(Stamp[I], 1);
  finally
    F.Free;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    WriteBuildStamp();
end;

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
