; Instalador único de NEXUS AI Ecosystem para Windows (Inno Setup 6.6 o posterior: modo oscuro).
; Vale también para Inno Setup 7: lo que cambió entre las dos versiones va con #if Ver, y lo que
; cambió de valor por defecto (AppVerName, TimeStampsInUTC) se fija aquí para que el instalador se
; comporte igual lo compile quien lo compile. El instalador sigue siendo de 32 bits (como con la 6)
; e instala en modo de 64 bits.
; Se compila con: ISCC /DStage=<carpeta NEXUS de build.ps1> /DAppVersion=<x.y.z> /DEdition=beta|dev
;                      /DArtDir=<imágenes de make_installer_art.py> nexus.iss
; Archivo en UTF-8 con BOM: así Inno Setup lee bien las tildes.

#ifndef Stage
  #error Falta /DStage
#endif
#ifndef ArtDir
  #error Falta /DArtDir (imagenes de packaging/make_installer_art.py)
#endif
#if Ver < EncodeVer(6,6,0)
  #error Hace falta Inno Setup 6.6 o posterior (modo oscuro del asistente)
#endif
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
; Edición: "beta" (la que se publica) o "dev" (la del desarrollador, en naranja). Las dos son la
; misma instalación (mismo AppId, carpeta, servicio y puerto): instalar una sustituye a la otra.
#ifndef Edition
  #define Edition "beta"
#endif
#if Edition == "dev"
  #define AppTitle "NEXUS Dev"
  #define ShortName "NEXUS Dev"
  #define OtherShortName "NEXUS"
  #define SetupBase "NEXUS-Dev-Setup-"
  #define ProgressAccent "$47B3FF"
#else
  #define AppTitle "NEXUS AI Ecosystem"
  #define ShortName "NEXUS"
  #define OtherShortName "NEXUS Dev"
  #define SetupBase "NEXUS-Setup-"
  #define ProgressAccent "$FFE500"
#endif

[Setup]
AppId={{8E0F6C1B-6C0E-4D7B-9E55-3B1E6A8D7A10}
AppName={#AppTitle}
AppVersion={#AppVersion}
; «NEXUS AI Ecosystem versión x.y.z» en la bienvenida, como siempre: Inno Setup 7 dejó de poner la
; palabra «versión» por su cuenta.
AppVerName={cm:NameAndVersion,{#AppTitle},{#AppVersion}}
AppPublisher=NEXUS
DefaultDirName={autopf}\NEXUS
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableWelcomePage=no
#ifndef ShowEula
DisableReadyPage=yes
#endif
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename={#SetupBase}{#AppVersion}
Compression=lzma2
SolidCompression=yes
; Fechas de los archivos como hasta ahora (hora local): en Inno Setup 7 el valor por defecto pasó a UTC.
TimeStampsInUTC=no
; Fondo azul de NEXUS e insignia naranja para la Dev. Setup elige el tamaño según la escala.
WizardStyle=modern dark
WizardImageFile={#ArtDir}\wizard-*.png
WizardSmallImageFile={#ArtDir}\small-*.png
WizardImageBackColor=$241408
#if Ver >= EncodeVer(7,0,0)
WizardBackColor=$241408
#endif
UninstallDisplayName={#AppTitle}
UninstallDisplayIcon={app}\desktop\nexus-desktop.exe
SetupIconFile=..\nexus_desktop\nexus.ico
CloseApplications=no
; Español si Windows está en español; si no, inglés (el primero de la lista).
LanguageDetectionMethod=uilanguage
ShowLanguageDialog=no
[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Messages]
english.WelcomeLabel1=Install {#ShortName}
spanish.WelcomeLabel1=Instalar {#ShortName}
english.FinishedHeadingLabel=[name] is ready
spanish.FinishedHeadingLabel=[name] está lista
; De tú, como el resto de NEXUS (el catálogo de Inno Setup habla de usted)
spanish.ClickNext=Pulsa Siguiente para continuar o Cancelar para salir de la instalación.
spanish.ClickFinish=Pulsa Finalizar para salir del asistente.
english.ClickNext=Click Next to continue, or Cancel to exit Setup.
english.ClickFinish=Click Finish to exit Setup.
spanish.WizardSelectTasks=Opciones
spanish.SelectTasksDesc=¿Quieres algo más?
spanish.SelectTasksLabel2=Marca lo que quieras que haga la instalación de [name] y pulsa Siguiente.
spanish.WizardReady=Todo listo
spanish.ReadyLabel1=Ya se puede instalar [name] en tu PC.
spanish.ReadyLabel2a=Pulsa Instalar para seguir, o Atrás si quieres cambiar algo.
spanish.InstallingLabel=Espera mientras se instala [name] en tu PC.
english.WizardSelectTasks=Options
english.SelectTasksDesc=Anything else?
english.SelectTasksLabel2=Tick what you'd like the [name] setup to do, then click Next.
english.WizardReady=All set
english.ReadyLabel1=[name] is ready to be installed on your PC.
english.ReadyLabel2a=Click Install to continue, or Back if you want to change something.
english.InstallingLabel=Please wait while [name] is installed on your PC.
english.FinishedLabel=[name] is installed. You'll find it in the Start menu and next to the clock (tray).
spanish.FinishedLabel=[name] está instalada. La encontrarás en el menú Inicio y junto al reloj (bandeja del sistema).

[CustomMessages]
; «[name/ver]» de la bienvenida (AppVerName, arriba): los mismos textos que trae Inno Setup.
english.NameAndVersion=%1 version %2
spanish.NameAndVersion=%1 versión %2
english.InstallBody=Version {#AppVersion}%n%nThe local sensor and FPS service starts with Windows. You can manage Windows startup in Settings.%n%nClose your games before installing.
spanish.InstallBody=Versión {#AppVersion}%n%nEl servicio local de sensores y FPS arranca con Windows. Podrás cambiar el inicio con Windows en Ajustes.%n%nCierra los juegos antes de instalar.
english.UpdateHeading=Update {#ShortName}
spanish.UpdateHeading=Actualizar {#ShortName}
english.UpdateButton=Update
spanish.UpdateButton=Actualizar
english.ProgressUpdate=Updating {#ShortName}
spanish.ProgressUpdate=Actualizando {#ShortName}
english.ProgressInstall=Installing {#ShortName}
spanish.ProgressInstall=Instalando {#ShortName}
english.ProgressKeep=Your profiles and backups will be kept.
spanish.ProgressKeep=Se conservarán tus perfiles y copias de seguridad.
english.ProgressSetup=Installing the app and its local service.
spanish.ProgressSetup=El servicio local de sensores y FPS arranca con Windows.
english.ProgressVersion=Version {#AppVersion}
spanish.ProgressVersion=Versión {#AppVersion}
english.StagePrepare=Prepare
spanish.StagePrepare=Preparar
english.StageCopy=Copy files
spanish.StageCopy=Copiar archivos
english.StageConfigure=Configure
spanish.StageConfigure=Configurar
english.PreparingInstall=Preparing your PC for installation…
spanish.PreparingInstall=Preparando tu PC para la instalación…
english.CopyingFiles=Copying files · %1 %
spanish.CopyingFiles=Copiando archivos · %1 %
english.UpdateBody=Version {#AppVersion}%n%nSetup will close NEXUS and update the app and local service. Your profiles and backups will be kept.%n%nClose your games before you continue.
spanish.UpdateBody=Versión {#AppVersion}%n%nSe cerrará NEXUS para actualizar la aplicación y el servicio local. Se conservarán tus perfiles y copias de seguridad.%n%nCierra tus juegos antes de continuar.
english.RemoveHeading=Uninstall {#ShortName}
spanish.RemoveHeading=Desinstalar {#ShortName}
english.RemoveSummary=The app and local service will be removed. Your backups will stay in .nexus-ai.
spanish.RemoveSummary=Se quitarán la aplicación y el servicio local. Tus copias de seguridad se conservarán en .nexus-ai.
english.RemovingTitle=Uninstalling {#ShortName}
spanish.RemovingTitle=Desinstalando {#ShortName}
english.RemoveKeep=Your backups will stay in the .nexus-ai folder.
spanish.RemoveKeep=Tus copias de seguridad se conservarán en la carpeta .nexus-ai.
english.RemovingFiles=Removing files · %1 %
spanish.RemovingFiles=Eliminando archivos · %1 %
english.RemoveComponents=Removing NEXUS files…
spanish.RemoveComponents=Eliminando los archivos de NEXUS…
english.ShareUsage=Share installation and usage statistics (optional)
spanish.ShareUsage=Compartir estadísticas de instalación y uso (opcional)
english.UsageDetails=Random ID, version, edition and installation. Every 5 minutes while running, activity and counts of update checks, support clicks, stars and survey responses. No game or PC details. Turn off in Settings.
spanish.UsageDetails=ID aleatorio, versión, edición e instalación. Cada 5 minutos con la app abierta, actividad y recuentos de actualizaciones consultadas, apoyos, estrellas y votos. Sin juegos ni datos del PC. Puedes desactivarlo en Ajustes.
english.StartupOption=Start NEXUS with Windows
spanish.StartupOption=Iniciar NEXUS con Windows
english.DesktopIcon=Create a desktop shortcut
spanish.DesktopIcon=Crear un acceso directo en el escritorio
english.Configuring=Setting up the NEXUS local service…
spanish.Configuring=Configurando el servicio local de NEXUS…
english.OpenApp=Open %1
spanish.OpenApp=Abrir %1
english.ClosingOld=Closing the previous version of NEXUS…
spanish.ClosingOld=Cerrando la versión anterior de NEXUS…
english.ConfigFailed=NEXUS was copied, but its setup failed:
spanish.ConfigFailed=NEXUS se copió, pero su configuración falló:
english.DetailsIn=Details in
spanish.DetailsIn=Detalle en
; Desinstalar: la casilla (marcada) que devuelve los juegos a como estaban antes de NEXUS.
english.RestoreGames=Put my games back the way they were
spanish.RestoreGames=Devolver mis juegos a como estaban
english.RestoreGamesInfo=Undo changes to game settings, Engine.ini, the graphics driver and Windows. Close your games first. Open games will be skipped.
spanish.RestoreGamesInfo=Se desharán los cambios en los juegos, Engine.ini, el controlador de la gráfica y Windows. Cierra tus juegos antes de continuar. Se omitirán los que sigan abiertos.
english.RestoreGamesContinue=Uninstall
spanish.RestoreGamesContinue=Desinstalar
english.RestoringGames=Closing NEXUS and restoring game settings…
spanish.RestoringGames=Cerrando NEXUS y restaurando los ajustes de los juegos…
english.ClosingNexus=Closing NEXUS and stopping the local service…
spanish.ClosingNexus=Cerrando NEXUS y deteniendo el servicio local…
english.PublicNetwork=NEXUS is installed, but Windows has your network marked as PUBLIC, so your phone won't be able to connect to this PC.%n%nTo fix it: Settings > Network & internet > (your Wi-Fi or Ethernet) > Network profile type > Private network.%n%nOnly do this on your home network, never on a network in a public place.
spanish.PublicNetwork=NEXUS está instalada, pero Windows tiene tu red marcada como PÚBLICA y así el teléfono no podrá conectar con este PC.%n%nPara arreglarlo: Configuración > Red e Internet > (tu Wi-Fi o Ethernet) > Tipo de perfil de red > Red privada.%n%nHazlo solo en la red de tu casa, nunca en una red de un sitio público.

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"

[Files]
Source: "{#ArtDir}\progress.bmp"; Flags: dontcopy
Source: "{#ArtDir}\remove.bmp"; DestDir: "{app}\setup"; Flags: ignoreversion
Source: "{#Stage}\desktop\*"; DestDir: "{app}\desktop"; Flags: recursesubdirs ignoreversion
Source: "{#Stage}\service\*"; DestDir: "{app}\service"; Flags: recursesubdirs ignoreversion
Source: "{#Stage}\agent\*"; DestDir: "{app}\agent"; Flags: recursesubdirs ignoreversion
Source: "{#Stage}\tools\*"; DestDir: "{app}\tools"; Flags: recursesubdirs ignoreversion
Source: "{#Stage}\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Stage}\THIRD-PARTY-NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "postinstall.ps1"; DestDir: "{app}\setup"; Flags: ignoreversion
Source: "preuninstall.ps1"; DestDir: "{app}\setup"; Flags: ignoreversion

[InstallDelete]
; Los accesos directos de la otra edición, si estaba instalada
Type: files; Name: "{autoprograms}\{#OtherShortName}.lnk"
Type: files; Name: "{autodesktop}\{#OtherShortName}.lnk"
#if Edition != "dev"
; La Beta no lleva la transmisión (Sunshine) ni el acceso remoto (Tailscale): se quita lo que
; dejara una versión anterior o la Dev. Los datos del usuario no están aquí y no se tocan.
Type: filesandordirs; Name: "{app}\tools\sunshine"
Type: filesandordirs; Name: "{app}\tools\tailnet"
#endif

[Registry]
; Direcciones nexus-ai://… : los botones de los avisos de Windows («Actualizar ahora», «Optimizar»).
Root: HKA; Subkey: "Software\Classes\nexus-ai"; ValueType: string; ValueName: ""; ValueData: "URL:NEXUS"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\nexus-ai"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\nexus-ai\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\desktop\nexus-desktop.exe,0"
Root: HKA; Subkey: "Software\Classes\nexus-ai\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\desktop\nexus-desktop.exe"" ""%1"""

[Icons]
; AppUserModelID: sin él, Windows no enseña los avisos a nombre de NEXUS ni con su logo.
Name: "{autoprograms}\{#ShortName}"; Filename: "{app}\desktop\nexus-desktop.exe"; AppUserModelID: "Haitianleo.NEXUS"
Name: "{autodesktop}\{#ShortName}"; Filename: "{app}\desktop\nexus-desktop.exe"; Check: CreateDesktopShortcut

; PowerShell de 64 bits a propósito: el de 32 bits escribiría en la rama
; WOW6432Node del registro y el servicio (64 bits) no vería la autorización.
[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup\postinstall.ps1"" -InstallDir ""{app}"" -Edition {#Edition}"; \
  StatusMsg: "{cm:Configuring}"; \
  BeforeInstall: StartBusy; AfterInstall: StopBusy; \
  Flags: runhidden waituntilterminated 64bit
Filename: "{app}\desktop\nexus-desktop.exe"; Parameters: "{code:StartupArgument}"; \
  Flags: waituntilterminated skipifsilent runasoriginaluser; Check: SaveStartupChoice
Filename: "{app}\desktop\nexus-desktop.exe"; Description: "{cm:OpenApp,{#ShortName}}"; \
  Flags: nowait postinstall skipifsilent runasoriginaluser
; Actualización desde la app (/SILENT /UPDATE=1): al terminar, NEXUS se vuelve a abrir sola.
Filename: "{app}\desktop\nexus-desktop.exe"; Flags: nowait runasoriginaluser; Check: IsAppUpdate

; La limpieza previa (preuninstall.ps1) la lanza el código al desinstalar (CurUninstallStepChanged):
; así puede pasarle -RestoreGames según la casilla. Una instalación que venga de una versión anterior
; conserva además su entrada [UninstallRun] antigua, que repite la limpieza sin restaurar: no hace daño.

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
// La app descarga la versión nueva, comprueba su huella y abre este instalador con /SILENT /UPDATE=1.
function IsAppUpdate: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:UPDATE|0}') = '1');
end;

var
  DesktopOption, StartupOption: TNewCheckBox;
#if Edition == "beta"
  UsageOption: TNewCheckBox;
  UsageInfo: TNewStaticText;
#endif
  Replacing: Boolean;

// Las etapas siguen el trabajo real. Sólo la copia de archivos tiene un porcentaje.
const
  Accent = {#ProgressAccent};
  Track = $483323;
  DimText = $C3AE9A;

var
  ProgressPanel: TPanel;
  StageNames: array[1..3] of TNewStaticText;
  StageTracks, StageFills: array[1..3] of TPanel;
  Detail, ProgressNote: TNewStaticText;
  Stage, Pulse, LastPercent: Integer;
  ProgressTimer: UINT_PTR;
  OriginalCaption: String;

function SetTimer(Wnd: HWND; ID: UINT_PTR; Interval: UINT; Callback: NativeInt): UINT_PTR;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(Wnd: HWND; ID: UINT_PTR): BOOL;
  external 'KillTimer@user32.dll stdcall';

function FlatPanel(Parent: TWinControl; X, Y, W, H: Integer; Color: TColor): TPanel;
begin
  Result := TPanel.Create(Parent);
  Result.Visible := False;
  Result.Parent := Parent;
  Result.BevelOuter := bvNone;
  Result.ParentBackground := False;
  Result.StyleElements := Result.StyleElements - [seClient];
  Result.Color := Color;
  Result.SetBounds(X, Y, W, H);
  Result.Visible := True;
end;

function ProgressText(Parent: TWinControl; S: String; X, Y, W, H, Size: Integer;
  Color: TColor; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(Parent);
  Result.Parent := Parent;
  Result.AutoSize := False;
  Result.Alignment := taCenter;
  Result.WordWrap := True;
  Result.StyleElements := Result.StyleElements - [seFont];
  Result.Font.Size := Size;
  Result.Font.Color := Color;
  if Bold then Result.Font.Style := [fsBold];
  Result.SetBounds(X, Y, W, H);
  Result.Caption := S;
end;

procedure BuildProgress;
var
  Art: TBitmapImage;
  W, H, Gap, Span, X, I: Integer;
  Heading, Note: String;
begin
  OriginalCaption := WizardForm.Caption;
  W := WizardForm.ClientWidth;
  H := WizardForm.Bevel.Top;
  ProgressPanel := FlatPanel(WizardForm, 0, 0, W, H, $241408);
  ProgressPanel.Visible := False;
  Art := TBitmapImage.Create(WizardForm);
  Art.Parent := ProgressPanel;
  Art.SetBounds(0, H div 40, W, H * 40 div 100);
  Art.Stretch := True;
  ExtractTemporaryFile('progress.bmp');
  Art.Bitmap.LoadFromFile(ExpandConstant('{tmp}\progress.bmp'));
  if Replacing then
  begin
    Heading := CustomMessage('ProgressUpdate');
    Note := CustomMessage('ProgressKeep');
  end else
  begin
    Heading := CustomMessage('ProgressInstall');
    Note := CustomMessage('ProgressSetup');
  end;
  ProgressText(ProgressPanel, Heading, 0, H*44 div 100, W, H div 10, 19, $FFF8F4, True);
  ProgressText(ProgressPanel, CustomMessage('ProgressVersion'), 0, H*55 div 100,
    W, H div 12, 10, DimText, False);
  Gap := ScaleX(10);
  Span := (W - 2*ScaleX(44) - 2*Gap) div 3;
  for I := 1 to 3 do
  begin
    X := (W - 3*Span - 2*Gap) div 2 + (I-1)*(Span + Gap);
    StageNames[I] := ProgressText(ProgressPanel, '', X, H*67 div 100,
      Span, H div 14, 10, DimText, True);
    StageTracks[I] := FlatPanel(ProgressPanel, X, H*75 div 100, Span, ScaleY(6), Track);
    StageFills[I] := FlatPanel(StageTracks[I], 0, 0, Span, ScaleY(6), Accent);
  end;
  StageNames[1].Caption := CustomMessage('StagePrepare');
  StageNames[2].Caption := CustomMessage('StageCopy');
  StageNames[3].Caption := CustomMessage('StageConfigure');
  Detail := ProgressText(ProgressPanel, '', ScaleX(18), H*83 div 100,
    W-ScaleX(36), H div 7, 11, $FFF8F4, False);
  ProgressNote := ProgressText(WizardForm, Note, ScaleX(20), H + ScaleY(13),
    W - WizardForm.CancelButton.Width - ScaleX(52), ScaleY(26), 9, DimText, False);
  ProgressNote.Alignment := taLeftJustify;
  ProgressNote.Visible := False;
end;

procedure AnimateProgress(Wnd: HWND; Msg: UINT; ID: UINT_PTR; Time: DWORD);
var
  Bar: TPanel;
begin
  if (ID <> ProgressTimer) or (Stage = 2) or (Stage = 0) then Exit;
  Bar := StageFills[Stage];
  Pulse := (Pulse + 1) mod 80;
  Bar.Left := Round((StageTracks[Stage].Width - Bar.Width) * Abs(40 - Pulse) / 40);
end;

procedure SetProgressStage(Current: Integer; S: String);
var
  I: Integer;
begin
  if (ProgressPanel = nil) or not ProgressPanel.Visible then Exit;
  Stage := Current;
  Pulse := 40;
  Detail.Caption := S;
  for I := 1 to 3 do
  begin
    if I = Stage then StageNames[I].Font.Color := Accent
    else if I < Stage then StageNames[I].Font.Color := $FFF8F4
    else StageNames[I].Font.Color := DimText;
    StageFills[I].Visible := I <= Stage;
    StageFills[I].Left := 0;
    if I < Stage then StageFills[I].Width := StageTracks[I].Width
    else if I = 2 then StageFills[I].Width := 0
    else StageFills[I].Width := StageTracks[I].Width div 3;
  end;
  ProgressPanel.Update;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
var
  Percent: Integer;
begin
  if (Stage <> 2) or (MaxProgress <= 0) then Exit;
  Percent := Round(100.0 * CurProgress / MaxProgress);
  if Percent = LastPercent then Exit;
  LastPercent := Percent;
  StageFills[2].Width := StageTracks[2].Width * Percent div 100;
  Detail.Caption := FmtMessage(CustomMessage('CopyingFiles'), [IntToStr(Percent)]);
end;

procedure StopProgressTimer;
begin
  if ProgressTimer <> 0 then KillTimer(0, ProgressTimer);
  ProgressTimer := 0;
end;

procedure DeinitializeSetup;
begin
  StopProgressTimer;
end;

procedure ShowProgress(Active: Boolean);
begin
  if ProgressPanel = nil then Exit;
  if Active then
  begin
    if Replacing then WizardForm.Caption := CustomMessage('UpdateHeading');
    ProgressPanel.Visible := True;
    ProgressPanel.BringToFront;
    ProgressNote.Visible := True;
    if Replacing then SetProgressStage(1, CustomMessage('ClosingOld'))
    else SetProgressStage(1, CustomMessage('PreparingInstall'));
    if ProgressTimer = 0 then
      ProgressTimer := SetTimer(0, 0, 35, CreateCallback(@AnimateProgress));
  end else if ProgressPanel.Visible then
  begin
    StopProgressTimer;
    Stage := 0;
    ProgressPanel.Visible := False;
    ProgressNote.Visible := False;
    WizardForm.Caption := OriginalCaption;
  end;
end;

procedure InitializeWizard;
begin
  Replacing := IsAppUpdate or FileExists(ExpandConstant('{autopf}\NEXUS\desktop\nexus-desktop.exe'));
  WizardForm.WelcomeLabel1.Font.Size := 19;
  WizardForm.WelcomeLabel1.Font.Style := [fsBold];
  WizardForm.WelcomeLabel2.Font.Size := 11;
  WizardForm.FinishedHeadingLabel.Font.Size := 17;
  WizardForm.PageNameLabel.Font.Style := [fsBold];
  WizardForm.NextButton.Font.Style := [fsBold];
  WizardForm.WelcomeLabel2.Caption := CustomMessage('InstallBody');
  WizardForm.ProgressGauge.Height := ScaleY(12);
  // Si falta el recurso visual, sigue disponible la página de progreso estándar.
  try
    BuildProgress;
  except
    if ProgressPanel <> nil then ProgressPanel.Visible := False;
    ProgressPanel := nil;
    Log(GetExceptionMessage);
  end;
  if Replacing then
  begin
    WizardForm.WelcomeLabel1.Caption := CustomMessage('UpdateHeading');
    WizardForm.WelcomeLabel2.Caption := CustomMessage('UpdateBody');
    WizardForm.PageNameLabel.Caption := CustomMessage('UpdateHeading');
  end;
  DesktopOption := TNewCheckBox.Create(WizardForm);
  DesktopOption.Parent := WizardForm.WelcomePage;
  DesktopOption.Caption := CustomMessage('DesktopIcon');
  DesktopOption.SetBounds(WizardForm.WelcomeLabel2.Left,
    WizardForm.WelcomePage.ClientHeight - ScaleY(108), WizardForm.WelcomeLabel2.Width, ScaleY(28));
  DesktopOption.Checked := not Replacing or
    FileExists(ExpandConstant('{autodesktop}\{#ShortName}.lnk')) or
    FileExists(ExpandConstant('{autodesktop}\{#OtherShortName}.lnk'));
  DesktopOption.Font.Size := 10;
  StartupOption := TNewCheckBox.Create(WizardForm);
  StartupOption.Parent := WizardForm.WelcomePage;
  StartupOption.Caption := CustomMessage('StartupOption');
  StartupOption.SetBounds(DesktopOption.Left, DesktopOption.Top + ScaleY(36),
    DesktopOption.Width, DesktopOption.Height);
  StartupOption.Font.Size := 10;
  StartupOption.Checked := True;
  StartupOption.Visible := not Replacing;
#if Edition == "beta"
  if not Replacing and not WizardSilent then
  begin
    DesktopOption.Top := WizardForm.WelcomePage.ClientHeight - ScaleY(186);
    StartupOption.Top := DesktopOption.Top + ScaleY(30);
    UsageOption := TNewCheckBox.Create(WizardForm);
    UsageOption.Parent := WizardForm.WelcomePage;
    UsageOption.Caption := CustomMessage('ShareUsage');
    UsageOption.SetBounds(DesktopOption.Left, StartupOption.Top + ScaleY(30), DesktopOption.Width, ScaleY(28));
    UsageOption.Checked := False;
    UsageInfo := TNewStaticText.Create(WizardForm);
    UsageInfo.Parent := WizardForm.WelcomePage;
    UsageInfo.AutoSize := False;
    UsageInfo.WordWrap := True;
    UsageInfo.SetBounds(UsageOption.Left + ScaleX(18), UsageOption.Top + ScaleY(30),
      UsageOption.Width - ScaleX(18), ScaleY(90));
    UsageInfo.Caption := CustomMessage('UsageDetails');
  end;
#endif
  WizardForm.WelcomeLabel2.Height := DesktopOption.Top - WizardForm.WelcomeLabel2.Top - ScaleY(8);
end;

function SaveStartupChoice: Boolean;
begin
  Result := not WizardSilent and not Replacing;
end;

function StartupArgument(Param: String): String;
begin
  if StartupOption.Checked then
    Result := '--setup-autostart=on'
  else
    Result := '--setup-autostart=off';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = wpSelectTasks) and not WizardSilent;
  if Result then
  begin
    if DesktopOption.Checked then
      WizardSelectTasks('desktopicon')
    else
      WizardSelectTasks('!desktopicon');
  end;
end;

// La tarea normal de Inno conserva /TASKS y la selección anterior en instalaciones silenciosas.
// La casilla visible decide en instalaciones manuales, aunque se omita la página de tareas.
function CreateDesktopShortcut: Boolean;
begin
  if WizardSilent then
    Result := WizardIsTaskSelected('desktopicon')
  else
    Result := DesktopOption.Checked;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
#ifndef ShowEula
  if CurPageID = wpWelcome then
  begin
    WizardForm.NextButton.SetBounds(WizardForm.ClientWidth - ScaleX(105),
      WizardForm.ClientHeight - ScaleY(38), ScaleX(95), ScaleY(30));
    WizardForm.CancelButton.SetBounds(WizardForm.NextButton.Left - ScaleX(105),
      WizardForm.NextButton.Top, ScaleX(95), ScaleY(30));
    if Replacing then
      WizardForm.NextButton.Caption := CustomMessage('UpdateButton')
    else
      WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
  end;
#endif
  if CurPageID = wpInstalling then
    WizardForm.CancelButton.Left := WizardForm.ClientWidth - WizardForm.CancelButton.Width - ScaleX(10);
  if CurPageID = wpFinished then
    WizardForm.NextButton.Left := WizardForm.ClientWidth - WizardForm.NextButton.Width - ScaleX(10);
  if (CurPageID = wpInstalling) and Replacing then
  begin
    WizardForm.PageNameLabel.Caption := CustomMessage('UpdateHeading');
    WizardForm.PageDescriptionLabel.Caption := CustomMessage('ProgressKeep');
  end;
  ShowProgress(CurPageID = wpInstalling);
end;

// Mientras el instalador trabaja a escondidas (cerrar la versión anterior, configurar
// el servicio) la barra se mueve y dice qué está haciendo: sin esto parecía parado.
procedure StartBusy;
begin
  if Stage = 2 then SetProgressStage(3, CustomMessage('Configuring'));
  WizardForm.FilenameLabel.Caption := '';
  WizardForm.ProgressGauge.Style := npbstMarquee;
end;

procedure StopBusy;
begin
  WizardForm.ProgressGauge.Style := npbstNormal;
end;

// El PowerShell de 64 bits desde este programa de 32 bits (instalador y desinstalador).
procedure RunPowerShell64(const Params: String);
var
  PowerShell: String;
  ResultCode: Integer;
#if Ver < EncodeVer(7,0,0)
  OldState: Boolean;
#endif
begin
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
#if Ver >= EncodeVer(7,0,0)
  // Inno Setup 7 quitó EnableFsRedirection; ExecWithNativeSysDir hace lo mismo para esta orden.
  ExecWithNativeSysDir(PowerShell, Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
#else
  // Inno Setup 6: sin redirección del sistema de archivos mientras dura la orden.
  OldState := EnableFsRedirection(False);
  try
    Exec(PowerShell, Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  finally
    EnableFsRedirection(OldState);
  end;
#endif
end;

// Antes de copiar archivos en una actualización hay que parar el servicio y el
// agente de la versión instalada, o sus ejecutables estarían en uso.
// Aquí nunca se pasa -RestoreGames: al actualizar no se restaura nada de ningún juego.
procedure StopOldVersion;
var
  Script, PowerShell: String;
  ResultCode: Integer;
begin
  if Replacing then WizardForm.StatusLabel.Caption := CustomMessage('ClosingOld')
  else WizardForm.StatusLabel.Caption := CustomMessage('PreparingInstall');
  StartBusy;
  try
    PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
    Script := ExpandConstant('{app}\setup\preuninstall.ps1');
    if FileExists(Script) then
      RunPowerShell64('-NoProfile -ExecutionPolicy Bypass -File "' + Script + '" -KeepConfig');
    // Por si la instalación anterior no trae ese script (versiones previas al
    // instalador): se detienen directamente el servicio y el agente.
    Exec(ExpandConstant('{sys}\sc.exe'), 'stop NexusService', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM nexus-agent.exe', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM nexus-desktop.exe', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    // Espera a que el servicio termine de pararse. Con Exec (y no Sleep) la ventana
    // sigue atendiendo y la barra no se congela.
    Exec(PowerShell, '-NoProfile -Command Start-Sleep -Seconds 3', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM nexus-service.exe', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
  finally
    StopBusy;
  end;
end;

#if Edition == "beta"
// La instalación sólo se registra si el servicio terminó bien y la persona lo pidió.
// La preferencia se guarda en la cuenta original, nunca en la cuenta elevada del instalador.
procedure SaveUsageChoice;
var
  Choice: String;
  Code: Integer;
begin
  if WizardSilent or Replacing then
    Exit;
  if UsageOption.Checked then
    Choice := '--setup-usage=on'
  else
    Choice := '--setup-usage=off';
  ExecAsOriginalUser(ExpandConstant('{app}\desktop\nexus-desktop.exe'), Choice,
    '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
#endif

// Si la configuración posterior falla, el usuario debe saberlo.
procedure CurStepChanged(CurStep: TSetupStep);
var
  LogFile, NL: String;
  Lines: TArrayOfString;
  I: Integer;
begin
  if CurStep = ssInstall then
  begin
    StopOldVersion;
    LastPercent := -1;
    SetProgressStage(2, CustomMessage('StageCopy'));
    CurInstallProgressChanged(0, 100);
  end;
  if CurStep = ssPostInstall then
  begin
    LogFile := ExpandConstant('{commonappdata}\NEXUS\logs\install.log');
    if LoadStringsFromFile(LogFile, Lines) then
      for I := GetArrayLength(Lines) - 1 downto 0 do
      begin
        if Pos('Configuracion terminada correctamente', Lines[I]) > 0 then
        begin
#if Edition == "beta"
          SaveUsageChoice;
#endif
          Break;
        end;
        if Pos('Configurando NEXUS en', Lines[I]) > 0 then
          Break;
        if Pos('ERROR:', Lines[I]) > 0 then
        begin
          NL := Chr(13) + Chr(10);
          MsgBox(CustomMessage('ConfigFailed') + NL + Lines[I] + NL + NL +
            CustomMessage('DetailsIn') + ' ' + LogFile, mbError, MB_OK);
          Break;
        end;
      end;
    // Red marcada como pública: el firewall de Windows no dejaría entrar al
    // teléfono. Solo se mira lo escrito por esta instalación.
    if LoadStringsFromFile(LogFile, Lines) then
      for I := GetArrayLength(Lines) - 1 downto 0 do
      begin
        if Pos('Configurando NEXUS en', Lines[I]) > 0 then
          Break;
        if Pos('AVISO-RED:', Lines[I]) > 0 then
        begin
          MsgBox(CustomMessage('PublicNetwork'), mbInformation, MB_OK);
          Break;
        end;
      end;
  end;
end;

// ---- Desinstalar

// «Devolver mis juegos a como estaban»: marcada salvo que la persona la quite. En una desinstalación
// silenciosa no hay a quién preguntar y se queda marcada.
var
  RestoreGames, CancelRemoval: Boolean;

function InitializeUninstall: Boolean;
begin
  RestoreGames := True;
  Result := True;
end;

// El icono y los textos se cargan antes de que se retire la carpeta de NEXUS.
function RemovalLabel(Parent: TWinControl; S: String; Y, H, Size: Integer;
  Color: TColor; Bold: Boolean): TNewStaticText;
begin
  Result := ProgressText(Parent, S, ScaleX(28), ScaleY(Y), Parent.ClientWidth - ScaleX(56),
    ScaleY(H), Size, Color, Bold);
  Result.Alignment := taLeftJustify;
end;

function RemovalCard(Host: TSetupForm; Heading: String; Height: Integer): TPanel;
var
  Art: TBitmapImage;
  Artwork: String;
begin
  Host.ClientWidth := ScaleX(444);
  Host.ClientHeight := ScaleY(Height);
  Result := FlatPanel(Host, 0, 0, Host.ClientWidth, Host.ClientHeight, $241408);
  Result.BringToFront;
  Artwork := ExpandConstant('{app}\setup\remove.bmp');
  if FileExists(Artwork) then
  begin
    Art := TBitmapImage.Create(Result);
    Art.Parent := Result;
    Art.SetBounds((Result.ClientWidth - ScaleX(136)) div 2, ScaleY(12), ScaleX(136), ScaleY(136));
    Art.Stretch := True;
    try
      Art.Bitmap.LoadFromFile(Artwork);
    except
      Art.Visible := False;
    end;
  end;
  RemovalLabel(Result, Heading, 157, 40, 20, $FFF8F4, True);
  RemovalLabel(Result, CustomMessage('ProgressVersion'), 201, 26, 12, Accent, True);
end;

// Después de confirmar la desinstalación y antes de que empiece: la casilla, ya marcada.
procedure AskRestoreGames;
var
  Form: TSetupForm;
  Card: TPanel;
  Box: TNewCheckBox;
  Go, CancelButton: TNewButton;
  W: Integer;
begin
  Form := CreateCustomForm(370, 420, False, False);
  try
    Form.Caption := CustomMessage('RemoveHeading');
    Card := RemovalCard(Form, CustomMessage('RemoveHeading'), 504);
    W := Card.ClientWidth - ScaleX(56);
    RemovalLabel(Card, CustomMessage('RemoveSummary'), 244, 48, 10, $FFF8F4, False);
    Box := TNewCheckBox.Create(Card);
    Box.Parent := Card;
    Box.SetBounds(ScaleX(28), ScaleY(304), W, ScaleY(26));
    Box.Font.Size := 10;
    Box.Font.Style := [fsBold];
    Box.Caption := CustomMessage('RestoreGames');
    Box.Checked := True;
    RemovalLabel(Card, CustomMessage('RestoreGamesInfo'), 339, 85, 10, DimText, False);
    CancelButton := TNewButton.Create(Card);
    CancelButton.Parent := Card;
    CancelButton.SetBounds(ScaleX(28), ScaleY(434), (W - ScaleX(12)) div 2, ScaleY(44));
    CancelButton.Font.Size := 10;
    CancelButton.Cancel := True;
    CancelButton.Caption := SetupMessage(msgButtonCancel);
    CancelButton.ModalResult := mrCancel;
    Go := TNewButton.Create(Card);
    Go.Parent := Card;
    Go.SetBounds(CancelButton.Left + CancelButton.Width + ScaleX(12), CancelButton.Top,
      CancelButton.Width, CancelButton.Height);
    Go.Caption := CustomMessage('RestoreGamesContinue');
    Go.Font.Size := 10;
    Go.Font.Style := [fsBold];
    Go.StyleElements := Go.StyleElements - [seFont];
    Go.Font.Color := Accent;
    Go.ModalResult := mrOk;
    Form.ActiveControl := CancelButton;
    CancelRemoval := Form.ShowModal <> mrOk;
    RestoreGames := Box.Checked;
  finally
    Form.Free;
  end;
end;

var
  RemovalTimer: UINT_PTR;
  RemovalTrack: TPanel;
  RemovalFill: TBitmapImage;
  RemovalStatus: TNewStaticText;
  RemovingFiles: Boolean;
  RemovalPulse, RemovalPercent: Integer;

procedure PaintRemovalProgress(Percent: Integer);
begin
  if Percent < 0 then
  begin
    // No hay una medida de avance mientras se cierra NEXUS o se restauran juegos.
    RemovalPulse := (RemovalPulse + 1) mod 80;
    RemovalFill.Width := RemovalTrack.Width div 3;
    RemovalFill.Left := Round((RemovalTrack.Width - RemovalFill.Width) * Abs(40 - RemovalPulse) / 40);
  end else if Percent <> RemovalPercent then
  begin
    RemovalPercent := Percent;
    RemovalFill.Left := 0;
    RemovalFill.Width := RemovalTrack.Width * Percent div 100;
    RemovalStatus.Caption := FmtMessage(CustomMessage('RemovingFiles'), [IntToStr(Percent)]);
  end;
end;

procedure RefreshRemoval(Wnd: HWND; Msg: UINT; ID: UINT_PTR; Time: DWORD);
var
  Bar: TNewProgressBar;
begin
  if (RemovalTimer = 0) or (ID <> RemovalTimer) then Exit;
  Bar := UninstallProgressForm.ProgressBar;
  if RemovingFiles and (Bar.Max > Bar.Min) and (Bar.Position > Bar.Min) then
    PaintRemovalProgress(Round(100.0 * (Bar.Position - Bar.Min) / (Bar.Max - Bar.Min)))
  else
    PaintRemovalProgress(-1);
end;

procedure BuildRemovalProgress(Host: TSetupForm);
var
  Card: TPanel;
  I: Integer;
  C: TColor;
begin
  Card := RemovalCard(Host, CustomMessage('RemovingTitle'), 422);
  RemovalLabel(Card, CustomMessage('RemoveKeep'), 243, 48, 10, $FFF8F4, False);
  RemovalTrack := FlatPanel(Card, ScaleX(28), ScaleY(311), Card.ClientWidth - ScaleX(56),
    ScaleY(8), $34220D);
  RemovalFill := TBitmapImage.Create(Card);
  RemovalFill.Parent := RemovalTrack;
  RemovalFill.Stretch := True;
  RemovalFill.Height := RemovalTrack.Height;
  // Una sola franja, estirada al ancho de cada avance, evita redibujar el degradado en cada pulso.
  RemovalFill.Bitmap.Width := 256;
  RemovalFill.Bitmap.Height := 1;
  for I := 0 to 255 do
  begin
    if Accent = $FFE500 then
      C := $FFE500 - (I * 115 div 255) * 256 + I * 26 div 255
    else
      C := $47B3FF - (I * 73 div 255) * 256 - (I * 45 div 255) * 65536;
    RemovalFill.Bitmap.Canvas.Pixels[I, 0] := C;
  end;
  RemovalStatus := RemovalLabel(Card, '', 333, 56, 10, DimText, False);
  if RestoreGames then RemovalStatus.Caption := CustomMessage('RestoringGames')
  else RemovalStatus.Caption := CustomMessage('ClosingNexus');
  RemovalPercent := -1;
  RemovalPulse := 39;
  PaintRemovalProgress(-1);
end;

procedure StopRemovalTimer;
begin
  if RemovalTimer <> 0 then KillTimer(0, RemovalTimer);
  RemovalTimer := 0;
end;

procedure DeinitializeUninstall;
begin
  StopRemovalTimer;
end;

procedure InitializeUninstallProgressForm;
begin
  UninstallProgressForm.PageNameLabel.Caption := CustomMessage('RemoveHeading');
  if not UninstallSilent then
    AskRestoreGames;
  if CancelRemoval then Exit;
  BuildRemovalProgress(UninstallProgressForm);
  RemovalTimer := SetTimer(0, 0, 40, CreateCallback(@RefreshRemoval));
end;

// Antes de borrar nada: se para NEXUS y, si la casilla sigue marcada, cada juego vuelve a como
// estaba. Lo que no se pueda (un juego abierto, un fallo) queda en install.log y se sigue.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Params: String;
begin
  if CurUninstallStep = usPostUninstall then StopRemovalTimer;
  if CurUninstallStep <> usUninstall then
    Exit;
  // Abort detiene la desinstalación en usUninstall, antes de ejecutar la limpieza.
  if CancelRemoval then
    Abort;
  Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\setup\preuninstall.ps1') + '"';
  if RestoreGames then
  begin
    Params := Params + ' -RestoreGames';
    UninstallProgressForm.StatusLabel.Caption := CustomMessage('RestoringGames');
  end
  else
    UninstallProgressForm.StatusLabel.Caption := CustomMessage('ClosingNexus');
  RunPowerShell64(Params);
  RemovingFiles := True;
  RemovalStatus.Caption := CustomMessage('RemoveComponents');
end;
