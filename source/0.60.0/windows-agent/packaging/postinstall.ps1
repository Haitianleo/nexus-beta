<#
Configuracion posterior a copiar los archivos de NEXUS. Lo ejecuta el instalador
como administrador; puede repetirse sin efectos secundarios.

  1. Autoriza al usuario de la sesion a hablar con NEXUS Service (HKLM).
  2. Registra e inicia NEXUS Service (arranque automatico, reinicio ante fallos).
  3. Crea la regla del firewall, limitada al agente, a redes privadas y a la
     red local o Tailscale.
  4. Crea la tarea que arranca el agente al iniciar sesion, sin privilegios y
     sin ventana, y lo inicia.
  5. Crea las reglas del firewall de la transmision (Sunshine), con el mismo
     limite de redes. No enciende la transmision: eso lo decide el usuario.
En la Beta (-Edition beta) las funciones del telefono llegan en una version
proxima: no se crea ninguna regla del firewall (y se quitan las que dejara una
version anterior) y el agente arranca solo en este PC ("serve --no-phone").
Desde la 0.40 la Beta tampoco lleva Sunshine ni Tailscale: si quedan sus carpetas
de una version anterior, se quitan (tools\sunshine y tools\tailnet).
No instala controladores. Registro en %ProgramData%\NEXUS\logs\install.log.
#>
param([Parameter(Mandatory = $true)][string]$InstallDir,
      [ValidateSet("beta", "dev")][string]$Edition = "dev")
$ErrorActionPreference = "Stop"
$ServiceName = "NexusService"
$TaskName = "NEXUS Agent"
$RuleName = "NEXUS Agent"
$Port = 47800
$LogDir = Join-Path $env:ProgramData "NEXUS\logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Log = Join-Path $LogDir "install.log"
function Write-Log([string]$Message) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Message" | Add-Content -Path $Log -Encoding UTF8
}

try {
    if (-not [Environment]::Is64BitProcess) {
        throw "Debe ejecutarse con PowerShell de 64 bits: el de 32 bits escribe en otra rama del registro."
    }
    $serviceExe = Join-Path $InstallDir "service\nexus-service.exe"
    $agentExe = Join-Path $InstallDir "agent\nexus-agent.exe"
    foreach ($file in $serviceExe, $agentExe) {
        if (-not (Test-Path $file)) { throw "Falta $file" }
    }
    Write-Log "Configurando NEXUS en $InstallDir (edicion $Edition)"
    $phone = $Edition -ne "beta"

    # El usuario de la sesion de escritorio: es quien usara NEXUS, aunque el
    # instalador se haya elevado con las credenciales de otro administrador.
    $account = (Get-CimInstance Win32_ComputerSystem).UserName
    if (-not $account) { throw "No hay ningun usuario con sesion iniciada en el escritorio" }
    $sid = (New-Object Security.Principal.NTAccount($account)).Translate(
        [Security.Principal.SecurityIdentifier]).Value
    Write-Log "Usuario de NEXUS: $account ($sid)"

    $key = "HKLM:\SOFTWARE\NEXUS\Service"
    New-Item -Path $key -Force | Out-Null
    New-ItemProperty -Path $key -Name "AllowedSids" -PropertyType MultiString -Value @($sid) -Force | Out-Null
    New-ItemProperty -Path $key -Name "InstallDir" -PropertyType String -Value $InstallDir -Force | Out-Null

    # --- servicio
    if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        & sc.exe delete $ServiceName | Out-Null
        Start-Sleep -Seconds 2
    }
    & $serviceExe --startup auto install | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "No se pudo registrar NEXUS Service (codigo $LASTEXITCODE)" }
    & sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/5000/restart/60000 | Out-Null
    Start-Service -Name $ServiceName
    Write-Log "NEXUS Service: $((Get-Service -Name $ServiceName).Status)"
    $stored = (Get-ItemProperty -Path $key -Name "AllowedSids").AllowedSids
    if ($stored -notcontains $sid) { throw "La autorizacion no quedo guardada en el registro" }

    # --- firewall: solo el agente, solo redes privadas, solo red local y Tailscale
    # En la Beta no se crea ninguna: el agente solo escucha en 127.0.0.1.
    Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if ($phone) {
        New-NetFirewallRule -DisplayName $RuleName -Description "Acceso de la app NEXUS al agente" `
            -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Program $agentExe `
            -Profile Private -RemoteAddress @("LocalSubnet", "100.64.0.0/10") | Out-Null
        Write-Log "Regla de firewall creada para el puerto $Port"
    } else {
        Write-Log "Beta: sin reglas de firewall (las funciones del telefono llegan en una version proxima)"
    }

    # --- firewall de la transmision: solo Sunshine de NEXUS, mismas redes. El
    # panel de Sunshine (47990) no se abre: solo se usa desde este PC.
    Get-NetFirewallRule -DisplayName "NEXUS Streaming" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    $sunshineExe = Join-Path $InstallDir "tools\sunshine\sunshine.exe"
    if ($phone -and (Test-Path $sunshineExe)) {
        # Sunshine exige que exista una carpeta "config" junto a su ejecutable y,
        # dentro de Archivos de programa, no puede crearla el. Queda vacia: NEXUS
        # le indica que guarde todo en la carpeta de datos del usuario.
        New-Item -ItemType Directory -Force (Join-Path $InstallDir "tools\sunshine\config") | Out-Null
        New-NetFirewallRule -DisplayName "NEXUS Streaming" -Description "Transmision de NEXUS al iPhone" `
            -Direction Inbound -Action Allow -Protocol TCP -LocalPort 47984, 47989, 48010 -Program $sunshineExe `
            -Profile Private -RemoteAddress @("LocalSubnet", "100.64.0.0/10") | Out-Null
        New-NetFirewallRule -DisplayName "NEXUS Streaming" -Description "Transmision de NEXUS al iPhone" `
            -Direction Inbound -Action Allow -Protocol UDP -LocalPort 47998, 47999, 48000 -Program $sunshineExe `
            -Profile Private -RemoteAddress @("LocalSubnet", "100.64.0.0/10") | Out-Null
        Write-Log "Reglas de firewall de la transmision creadas"
    }

    # --- acceso remoto: el nodo de Tailscale de NEXUS. Sin esta regla Windows
    # preguntaria con una ventana la primera vez. Solo es UDP y solo para ese
    # programa: lo que llega va cifrado y Tailscale descarta lo que no viene de
    # un equipo de la misma cuenta. No enciende el acceso remoto.
    Get-NetFirewallRule -DisplayName "NEXUS Remote Access" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    $tailnetExe = Join-Path $InstallDir "tools\tailnet\nexus-tailnet.exe"
    if ($phone -and (Test-Path $tailnetExe)) {
        New-NetFirewallRule -DisplayName "NEXUS Remote Access" -Description "Red privada de NEXUS (Tailscale)" `
            -Direction Inbound -Action Allow -Protocol UDP -Program $tailnetExe | Out-Null
        Write-Log "Regla de firewall del acceso remoto creada"
    }

    # --- la Beta no lleva la transmision (Sunshine) ni el acceso remoto (Tailscale). Si quedaron de
    # una version anterior o de la Dev y el instalador no pudo borrarlos (un programa abierto), se
    # quitan aqui. Solo esas dos carpetas del programa; los datos del usuario no estan ahi.
    if (-not $phone) {
        foreach ($old in "tools\sunshine", "tools\tailnet") {
            $folder = Join-Path $InstallDir $old
            if (Test-Path $folder) {
                Remove-Item $folder -Recurse -Force -ErrorAction SilentlyContinue
                if (Test-Path $folder) { Write-Log "AVISO: no se pudo quitar $folder" }
                else { Write-Log "Beta: quitada la carpeta $old de una version anterior" }
            }
        }
    }

    # --- red: las reglas anteriores solo valen en redes que Windows tiene
    # marcadas como privadas. En una red marcada como publica (lo habitual en una
    # red nueva) el telefono no podria conectar: se avisa, no se cambia nada.
    $public = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue |
        Where-Object { $_.NetworkCategory -eq "Public" -and $_.IPv4Connectivity -ne "Disconnected" })
    if ($phone -and $public.Count -gt 0) {
        Write-Log "AVISO-RED: la red '$($public[0].Name)' esta marcada como publica en Windows."
    }
    # --- agente: un proceso de una instalacion anterior que ocupe el puerto
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Get-Process -Name "nexus-agent" -ErrorAction SilentlyContinue | Stop-Process -Force
    $busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($processId in $busy) {
        Write-Log "Deteniendo el proceso $processId, que ocupaba el puerto $Port"
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }

    # --at-logon: si la persona quito "Iniciar con Windows" en NEXUS, el agente sale nada mas arrancar
    $serveArgs = if ($phone) { "serve --remote --at-logon" } else { "serve --no-phone --at-logon" }
    $action = New-ScheduledTaskAction -Execute $agentExe -Argument $serveArgs `
        -WorkingDirectory (Split-Path $agentExe)
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $account
    $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings `
        -Description "Agente de NEXUS AI Ecosystem (sin privilegios)" -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    Write-Log "Tarea '$TaskName' creada e iniciada para $account"

    # --- aplicacion de escritorio: en la bandeja del sistema al iniciar sesion
    $desktopExe = Join-Path $InstallDir "desktop\nexus-desktop.exe"
    if (Test-Path $desktopExe) {
        Get-Process -Name "nexus-desktop" -ErrorAction SilentlyContinue | Stop-Process -Force
        $desktopAction = New-ScheduledTaskAction -Execute $desktopExe -Argument "--hidden --at-logon" `
            -WorkingDirectory (Split-Path $desktopExe)
        Register-ScheduledTask -TaskName "NEXUS Desktop" -Action $desktopAction -Trigger $trigger `
            -Principal $principal -Settings $settings `
            -Description "Icono de NEXUS en la bandeja del sistema" -Force | Out-Null
        Start-ScheduledTask -TaskName "NEXUS Desktop"
        Write-Log "Tarea 'NEXUS Desktop' creada e iniciada"
    }

    if (-not (Get-CimInstance Win32_SystemDriver -Filter "Name='PawnIO'" -ErrorAction SilentlyContinue)) {
        Write-Log "AVISO: falta el controlador de sensores PawnIO; no habra temperatura de CPU ni ventiladores."
    }
    Write-Log "Configuracion terminada correctamente"
    exit 0
}
catch {
    Write-Log "ERROR: $($_.Exception.Message)"
    exit 1
}
