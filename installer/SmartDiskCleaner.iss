; Установщик Smart Disk Cleaner (Inno Setup 6).
; Собирается из tools/build_release.py:
;   ISCC /DAppVersion=1.2.0 /DSourceDir=dist\SmartDiskCleaner /DOutputDir=dist installer\SmartDiskCleaner.iss
;
; * установка для текущего пользователя, без прав администратора
;   (%LOCALAPPDATA%\Programs\Smart Disk Cleaner); можно выбрать «для всех»;
; * ярлык в меню «Пуск», по желанию — на рабочем столе;
; * при удалении программа спрашивает, удалить ли и данные (настройки, историю,
;   журнал и карантин) — по умолчанию данные остаются.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\SmartDiskCleaner"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

#define AppName "Smart Disk Cleaner"
#define AppId "SmartDiskCleaner"
#define AppExe "SmartDiskCleaner.exe"

[Setup]
AppId={{8E1F5C0A-3B7D-4C2A-9A51-5D6E0B7C4F21}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=vygaslav03
AppPublisherURL=https://github.com/vygaslav03/SmartDiskCleaner
AppSupportURL=https://github.com/vygaslav03/SmartDiskCleaner/issues
AppUpdatesURL=https://github.com/vygaslav03/SmartDiskCleaner/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename={#AppId}-{#AppVersion}-setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[CustomMessages]
en.RemoveData=Also delete Smart Disk Cleaner data?%n%nSettings, clean-up history, logs and the QUARANTINE (files you could still restore) in:%n%1%n%nChoose "No" to keep them.
ru.RemoveData=Удалить также данные Smart Disk Cleaner?%n%nНастройки, историю очистки, журналы и КАРАНТИН (файлы, которые ещё можно восстановить) в папке:%n%1%n%nВыберите «Нет», чтобы сохранить их.
uk.RemoveData=Видалити також дані Smart Disk Cleaner?%n%nНалаштування, історію очищення, журнали та КАРАНТИН (файли, які ще можна відновити) у теці:%n%1%n%nОберіть «Ні», щоб зберегти їх.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) then
  begin
    DataDir := ExpandConstant('{localappdata}\{#AppId}');
    if DirExists(DataDir) then
      if MsgBox(FmtMessage(CustomMessage('RemoveData'), [DataDir]), mbConfirmation,
                MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
