; Inno Setup betiği: Windows kurulum dosyası
#define AppName "Saklaz Short Studio"
#define AppVersion "1.0.2"

[Setup]
AppId={{5B8F0E52-6A3C-4C1D-9E47-3A1F5C2B7D90}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Saklaz
DefaultDirName={autopf}\Saklaz Short Studio
DefaultGroupName={#AppName}
OutputBaseFilename=SaklazShortStudio-Kurulum-{#AppVersion}
SetupIconFile=..\shortstudio\web\icon.ico
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
WizardStyle=modern

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "Masaüstüne kısayol koy"; GroupDescription: "Kısayollar:"
Name: "firewall"; Description: "Telefondan bağlanabilmek için Windows güvenlik duvarına izin ekle (sadece evdeki aynı ağ; yönetici izni sorar)"; GroupDescription: "Telefon bağlantısı:"

[Files]
Source: "..\dist\SaklazShortStudio\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\SaklazShortStudio.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\SaklazShortStudio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SaklazShortStudio.exe"; Description: "Şimdi aç"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  Exe, Params: String;
  Rc: Integer;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('firewall') then
  begin
    Exe := ExpandConstant('{app}\SaklazShortStudio.exe');
    Params := '/c netsh advfirewall firewall delete rule name=all program="' + Exe + '" & ' +
      'netsh advfirewall firewall add rule name="Saklaz Short Studio" dir=in action=allow ' +
      'program="' + Exe + '" enable=yes profile=any remoteip=localsubnet';
    { izin penceresi reddedilirse kurulum yine de devam eder }
    ShellExec('runas', ExpandConstant('{sys}\cmd.exe'), Params, '', SW_HIDE, ewWaitUntilTerminated, Rc);
  end;
end;
