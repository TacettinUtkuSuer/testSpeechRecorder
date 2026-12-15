; Test Loglayıcı — Inno Setup kurulum betiği
;
; Derleme (GitHub Actions bunu otomatik yapar):
;   ISCC.exe /DMyAppVersion=1.0.0 installer\TestLoglayici.iss
;
; Gerekli derleme girdileri:
;   build\python\   gömülü Python 3.12 (pythonw.exe dahil)
;   build\uv\uv.exe izole ortam kurulum aracı
;
; Veri koruma: Program kodları {app} (C:\Program Files\TestLoglayici) altına kurulur.
; Test kayıtları (C:\Test_Kayitlari), config.json, venv, modeller ve ses profilleri
; %LOCALAPPDATA%\TestLoglayici altındadır; bu betik oraya HİÇBİR ZAMAN dokunmaz.

#define MyAppName "Test Loglayıcı"
#define MyAppExeDir "TestLoglayici"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define BuildDir "..\build"

[Setup]
AppId={{8F2C6B1E-4C3A-4E7B-9D2A-5B1F0C7E9A31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher=Test Loglayıcı
VersionInfoVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppExeDir}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=TestLoglayici_Setup_v{#MyAppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\assets\icon.ico
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; Uygulama veya ilk kurulum ekranı açıkken güncellemeye başlamadan önce kullanıcıyı uyarır
AppMutex=TestLoglayici_App,TestLoglayici_Launcher
CloseApplications=no

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "Masaüstüne kısayol oluştur"; GroupDescription: "Kısayollar:"
Name: "autostart"; Description: "Windows açılınca arka planda başlat (sistem tepsisinde)"; GroupDescription: "Başlangıç:"; Flags: unchecked
Name: "usbpower"; Description: "USB seçici askıya almayı kapat (uzun kayıtlarda USB mikrofon kopmalarını önler — önerilir)"; GroupDescription: "Saha dayanıklılığı:"

[InstallDelete]
; Yalnızca program kodları yenilenir (silinen eski dosyalar geride kalmasın diye)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\uv"

[Files]
Source: "{#BuildDir}\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#BuildDir}\uv\uv.exe"; DestDir: "{app}\uv"; Flags: ignoreversion
Source: "..\app\*"; DestDir: "{app}\app"; Excludes: "__pycache__,*.pyc"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\icon.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\docs\KURULUM.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\VERSION"; DestDir: "{app}"; Flags: ignoreversion; AfterInstall: WriteInstallInfo

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.pyw"""; WorkingDir: "{app}\app"; IconFilename: "{app}\assets\icon.ico"; Comment: "Mühendislik test ses ve olay loglama"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.pyw"""; WorkingDir: "{app}\app"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon
Name: "{commonstartup}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.pyw"" --autostart"; WorkingDir: "{app}\app"; IconFilename: "{app}\assets\icon.ico"; Tasks: autostart

[Run]
; Python kodlarını önceden derle (Program Files'a kullanıcı yazamaz; açılış hızlanır)
Filename: "{app}\python\python.exe"; Parameters: "-m compileall -q ""{app}\app"""; Flags: runhidden waituntilterminated; StatusMsg: "Program dosyaları hazırlanıyor..."
; Güvenlik duvarı: seçilen port için gelen bağlantılara izin (tablet/telefondan erişim)
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""TestLoglayici"""; Flags: runhidden waituntilterminated; StatusMsg: "Güvenlik duvarı ayarlanıyor..."
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""TestLoglayici"" dir=in action=allow protocol=TCP localport={code:GetPort} profile=any"; Flags: runhidden waituntilterminated
; USB seçici askıya alma: kapalı (AC ve pil)
Filename: "{sys}\powercfg.exe"; Parameters: "/SETACVALUEINDEX SCHEME_CURRENT 2a737441-1930-4402-8d77-b2bebba308a3 48e6b7a6-50f5-4782-a5d4-53bb8f07e226 0"; Flags: runhidden waituntilterminated; Tasks: usbpower
Filename: "{sys}\powercfg.exe"; Parameters: "/SETDCVALUEINDEX SCHEME_CURRENT 2a737441-1930-4402-8d77-b2bebba308a3 48e6b7a6-50f5-4782-a5d4-53bb8f07e226 0"; Flags: runhidden waituntilterminated; Tasks: usbpower
Filename: "{sys}\powercfg.exe"; Parameters: "/SETACTIVE SCHEME_CURRENT"; Flags: runhidden waituntilterminated; Tasks: usbpower
; Kurulum bitince uygulamayı kullanıcının kendi hesabıyla başlat (veri %LOCALAPPDATA%'ya doğru yazılsın)
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.pyw"""; WorkingDir: "{app}\app"; Description: "{#MyAppName} uygulamasını başlat"; Flags: postinstall nowait skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""TestLoglayici"""; Flags: runhidden; RunOnceId: "TestLoglayiciFirewall"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: files; Name: "{app}\install.json"

[Messages]
turkish.FinishedLabel=Kurulum tamamlandı.%n%nİlk açılışta kütüphaneler ve yapay zeka modelleri bir kereliğine indirilecektir (internet bağlantısı gerekir). Test kayıtlarınız C:\Test_Kayitlari klasöründe saklanır ve güncellemelerde silinmez.

[Code]
var
  PortPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  PortPage := CreateInputQueryPage(wpSelectTasks,
    'Yerel Port Numarası',
    'Arayüzün çalışacağı port',
    'Uygulama arayüzü tarayıcıda http://localhost:PORT adresinde açılır. ' +
    'Aynı ağdaki tablet/telefonlardan da http://<bilgisayar-ip>:PORT ile erişilebilir. ' +
    'Varsayılan değer çoğu durumda uygundur.');
  PortPage.Add('Port (1024 - 65535):', False);
  PortPage.Values[0] := GetPreviousData('Port', '8765');
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Port', PortPage.Values[0]);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  P: Integer;
begin
  Result := True;
  if CurPageID = PortPage.ID then
  begin
    P := StrToIntDef(Trim(PortPage.Values[0]), -1);
    if (P < 1024) or (P > 65535) then
    begin
      MsgBox('Lütfen 1024 ile 65535 arasında geçerli bir port numarası girin.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function GetPort(Param: String): String;
begin
  Result := IntToStr(StrToIntDef(Trim(PortPage.Values[0]), 8765));
end;

procedure WriteInstallInfo;
var
  S: String;
begin
  { Kurulum yönetici olarak çalıştığından kullanıcının %LOCALAPPDATA% dizinine yazmaz.
    Başlatıcı bu dosyayı okuyup portu kullanıcının config.json dosyasına aktarır. }
  S := '{' + #13#10 +
       '  "port": ' + GetPort('') + ',' + #13#10 +
       '  "install_id": "' + GetDateTimeString('yyyymmddhhnnsszzz', #0, #0) + '",' + #13#10 +
       '  "version": "{#MyAppVersion}"' + #13#10 +
       '}' + #13#10;
  if not SaveStringToFile(ExpandConstant('{app}\install.json'), S, False) then
    MsgBox('install.json yazılamadı; varsayılan port (8765) kullanılacak.', mbInformation, MB_OK);
end;
