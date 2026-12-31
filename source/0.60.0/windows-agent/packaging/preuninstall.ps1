<#
Limpieza previa a borrar los archivos de NEXUS. Lo ejecuta el desinstalador (y
el instalador antes de actualizar) como administrador.

Retira: la aplicacion de escritorio y su tarea, la tarea y el proceso del agente, NEXUS Service, la regla del
firewall (agente y transmision) y la clave HKLM\SOFTWARE\NEXUS.

Conserva a proposito:
  - Los datos del usuario (%USERPROFILE%\.nexus-ai): dispositivos emparejados,
    copias de seguridad de la configuracion de los juegos e historial.
  - El controlador PawnIO, que es un componente del sistema independiente.
  - Los registros de %ProgramData%\NEXUS\logs.
Con -KeepConfig (actualizacion) no se borra la clave del registro.

Con -RestoreGames (solo al desinstalar, si la persona dejo marcada la casilla "Devolver mis juegos
a como estaban") se deshace antes, juego por juego, todo lo que NEXUS cambio: archivo de ajustes,
Engine.ini, guardados de ajustes (.sav), controlador de la grafica y preferencia de Windows. Es el
mismo "Restaurar todo" de la aplicacion. Un juego abierto o un fallo se anotan en install.log y la
desinstalacion sigue. Al actualizar (-KeepConfig) no se restaura nunca nada, aunque se pida.
#>
param([switch]$KeepConfig, [switch]$RestoreGames)
$ErrorActionPreference = "Continue"
$LogDir = Join-Path $env:ProgramData "NEXUS\logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Log = Join-Path $LogDir "install.log"
function Write-Log([string]$Message) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Message" | Add-Content -Path $Log -Encoding UTF8
}

# "Restaurar todo" de cada juego, con el agente ya parado. Lo hace el propio programa de NEXUS
# (nexus-agent.exe restore-games), como el usuario de la sesion de escritorio y sin privilegios:
# igual que el agente, para leer su carpeta de datos y su parte del registro de Windows.
$RestoreTimeout = 180
function Restore-Games {
    try {
        $agentExe = Join-Path (Split-Path $PSScriptRoot -Parent) "agent\nexus-agent.exe"
        if (-not (Test-Path $agentExe)) { Write-Log "Juegos: AVISO: falta $agentExe; no se restaura nada"; return }
        $account = (Get-CimInstance Win32_ComputerSystem).UserName
        if (-not $account) { Write-Log "Juegos: AVISO: no hay sesion de escritorio; no se restaura nada"; return }
        $sid = (New-Object Security.Principal.NTAccount($account)).Translate(
            [Security.Principal.SecurityIdentifier]).Value
        $userHome = (Get-CimInstance Win32_UserProfile -Filter "SID='$sid'").LocalPath
        if (-not $userHome) { Write-Log "Juegos: AVISO: no se encuentra la carpeta de $account; no se restaura nada"; return }
        $dataDir = Join-Path $userHome ".nexus-ai"
        if (-not (Test-Path $dataDir)) { Write-Log "Juegos: NEXUS no tiene datos de $account; nada que restaurar"; return }
        $report = Join-Path $dataDir "logs\uninstall-restore.log"
        Remove-Item $report -Force -ErrorAction SilentlyContinue
        $arguments = "restore-games --report `"$report`""
        $limit = (Get-Date).AddSeconds($RestoreTimeout)
        Write-Log "Juegos: devolviendo los juegos de $account a como estaban"
        if ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value -eq $sid) {
            $process = Start-Process -FilePath $agentExe -ArgumentList $arguments -PassThru -WindowStyle Hidden
            if (-not $process.WaitForExit($RestoreTimeout * 1000)) { $process.Kill() }
        } else {
            # El desinstalador se elevo con otra cuenta: una tarea de un solo uso lo ejecuta como el usuario.
            $task = "NEXUS Restore Games"
            $action = New-ScheduledTaskAction -Execute $agentExe -Argument $arguments `
                -WorkingDirectory (Split-Path $agentExe)
            $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
            Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
            Start-ScheduledTask -TaskName $task
            while (-not (Test-Path $report) -and (Get-Date) -lt $limit) { Start-Sleep -Milliseconds 500 }
            Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
        }
        if (Test-Path $report) {
            Get-Content $report -Encoding UTF8 | ForEach-Object { Write-Log $_ }
        } else {
            Write-Log "Juegos: AVISO: la restauracion no termino en $RestoreTimeout s; las copias siguen en $dataDir"
        }
    } catch {
        Write-Log "Juegos: AVISO: $($_.Exception.Message)"
    }
}

Write-Log "Retirando NEXUS (KeepConfig=$KeepConfig, 64 bits=$([Environment]::Is64BitProcess))"
Stop-ScheduledTask -TaskName "NEXUS Desktop" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "NEXUS Desktop" -Confirm:$false -ErrorAction SilentlyContinue
Get-Process -Name "nexus-desktop" -ErrorAction SilentlyContinue | Stop-Process -Force
Stop-ScheduledTask -TaskName "NEXUS Agent" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "NEXUS Agent" -Confirm:$false -ErrorAction SilentlyContinue
Get-Process -Name "nexus-agent", "nexus-cli" -ErrorAction SilentlyContinue | Stop-Process -Force
# Sunshine cae con el agente; por si quedo alguno, solo el que pertenece a NEXUS.
Get-Process -Name "sunshine" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "*\NEXUS\tools\sunshine\*" } | Stop-Process -Force
# Lo mismo con el nodo de la red privada (acceso remoto): asi sus archivos se pueden sustituir o
# quitar (la Beta 0.40 ya no lo lleva).
Get-Process -Name "nexus-tailnet" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "*\NEXUS\tools\tailnet\*" } | Stop-Process -Force

# Con el agente parado (nadie mas escribe en los juegos) y antes de borrar nada del programa.
if ($RestoreGames -and -not $KeepConfig) { Restore-Games }

if (Get-Service -Name "NexusService" -ErrorAction SilentlyContinue) {
    Stop-Service -Name "NexusService" -Force -ErrorAction SilentlyContinue
    & sc.exe delete "NexusService" | Out-Null
    Start-Sleep -Seconds 2
}
# Por si el servicio se detuvo a la fuerza y quedo una captura abierta.
Get-Process -Name "PresentMon*" -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "*\NEXUS\tools\*" } | Stop-Process -Force
& logman.exe stop NexusFPS -ets 2>$null | Out-Null

Get-NetFirewallRule -DisplayName "NEXUS Agent" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-NetFirewallRule -DisplayName "NEXUS Streaming" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-NetFirewallRule -DisplayName "NEXUS Remote Access" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
if (-not $KeepConfig) {
    # Con reg.exe y no con Remove-Item: en Windows 11 el proveedor de registro de
    # PowerShell falla con "Requested registry access is not allowed" incluso
    # como administrador (comprobado), y lo hace sin detener el script.
    foreach ($view in "/reg:64", "/reg:32") {
        & reg.exe delete "HKLM\SOFTWARE\NEXUS" /f $view 2>$null | Out-Null
    }
    foreach ($key in "HKLM:\SOFTWARE\NEXUS", "HKLM:\SOFTWARE\WOW6432Node\NEXUS") {
        if (Test-Path $key) { Write-Log "AVISO: no se pudo borrar $key" }
    }
}
Write-Log "NEXUS retirado"
exit 0
