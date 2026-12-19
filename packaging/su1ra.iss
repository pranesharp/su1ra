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
// Inno's built-in GetDateTimeString gives us the local time; convert to
// epoch seconds by hand (no GetUnixTime in this Inno version).
// Local UTC offset in minutes (e.g. +330 for IST). GetTimeZoneInformation's
// Bias is UTC = local + bias, so local = UTC + (-Bias - DaylightBias).
// The struct is declared by hand (Inno's Pascal Script has no built-in type):
// 172 bytes = 4 (Bias) + 64 (StandardName) + 16 (StandardDate) + 4
// (StandardBias) + 64 (DaylightName) + 16 (DaylightDate) + 4 (DaylightBias).
type
  TTimeZoneInfo = record
    Bias: LongInt;
    StandardName: array[0..63] of WideChar;
    StandardDate: array[0..15] of Byte;
    StandardBias: LongInt;
    DaylightName: array[0..63] of WideChar;
    DaylightDate: array[0..15] of Byte;
    DaylightBias: LongInt;
  end;

function GetTimeZoneInformation(var lpTimeZoneInformation: TTimeZoneInfo): Cardinal;
  external 'GetTimeZoneInformation@kernel32.dll stdcall';

function UtcOffsetMinutes(): Integer;
var
  TZ: TTimeZoneInfo;
  Id: Cardinal;
begin
  Id := GetTimeZoneInformation(TZ);
  if Id = 2 then
    Result := -(TZ.Bias + TZ.DaylightBias)
  else if Id = 1 then
    Result := -(TZ.Bias + TZ.StandardBias)
  else
    Result := -TZ.Bias;
end;

function UnixNow(): Int64;
var
  S: String;
  Y, M, D, H, Mi, Se: Integer;
  Days: Int64;
  I: Integer;
begin
  // 'yyyy-mm-dd hh:nn:ss' — fixed-width, locale-independent separators.
  // GetDateTimeString is LOCAL time; updates.py compares against GitHub's
  // UTC updated_at, so subtract the local UTC offset (GetTimeZoneInformation).
  S := GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':');
  Y := StrToInt(Copy(S, 1, 4));
  M := StrToInt(Copy(S, 6, 2));
  D := StrToInt(Copy(S, 9, 2));
  H := StrToInt(Copy(S, 12, 2));
  Mi := StrToInt(Copy(S, 15, 2));
  Se := StrToInt(Copy(S, 18, 2));
  H := H - UtcOffsetMinutes() div 60;
  Mi := Mi - UtcOffsetMinutes() mod 60;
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
  Result := Days * 86400 + H * 3600 + Mi * 60 + Se;
end;

procedure WriteBuildStamp();
var
  StampPath: string;
  Stamp: String;
begin
  StampPath := ExpandConstant('{userappdata}\su1ra\build-stamp');
  ForceDirectories(ExtractFileDir(StampPath));
  Stamp := IntToStr(UnixNow());
  SaveStringToFile(StampPath, Stamp, False);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    WriteBuildStamp();
end;

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
