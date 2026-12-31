# NEXUS 0.60.0 · Windows beta · Source available for review

Código de la beta pública disponible para consulta. [Ver la versión 0.60.0](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.60.0-beta). Las instrucciones de compilación son para el titular y sus colaboradores autorizados.

[Español](#español) · [Build from source](BUILD.md) · [Source inspection terms](LICENSE) · [Privacy](PRIVACY.md) · [Contribute](CONTRIBUTING.md)

NEXUS helps PC players decide which graphics settings are worth lowering. It compares average FPS, 1% lows and frames over 50 ms per minute. Try a similar scene before and after changing one setting. A higher FPS average can still come with more stutter.

## What's included

- **Windows client.** Browse games, select a graphics profile and set an FPS target. Use recommendations, changes on exit or compatible live adjustments. Game support varies. A setting that exists only in a game's memory may be unavailable.
- **Community.** Optional text chat with nicknames, blocking, reporting and deletion of your messages. The room and the source review poll use separate identities. The shared room uses Cloudflare. Votes are optional. The app sends an answer only if you choose Yes or No. [Run the room](community/README.md).
- **Profiles.** Explore 185 bundled game guides. They estimate the performance cost and visual impact of settings. The app uses them to prioritize tests. They are not measured results from 185 games.
- **Transparency.** Check permissions, privacy choices and the service installed with NEXUS. Open a game in Games → Configure to review changes or restore its settings.
- **Portable.** Build a single offline HTML file to inspect common graphics keys in a file you select and compare two frame-time CSV files. No installation or administrator privileges required for the viewer.

## Before running

The Windows installer requires administrator privileges to register a service that starts with Windows. The service provides sensor readings, frame measurements and supported cooling controls. This installer is unsigned. The installer replaces the existing NEXUS or Dev installation. The independent viewer does not. [How to build and verify](BUILD.md).

This tree corresponds to the 0.60.0 public Windows client and includes the shared room service. Administrative tools, user data and deployment secrets are excluded. The Windows executable has [separate terms](https://github.com/Haitianleo/nexus-beta/blob/v0.60.0-beta/LICENSE.md).

## Español

NEXUS ayuda a decidir qué ajustes gráficos conviene bajar. Compara los FPS medios, el 1 % de fotogramas más lentos y cuántos superan 50 ms por minuto. Repite la misma escena con un solo cambio para interpretar las diferencias.

En **Comunidad** puedes consultar las fichas, revisar los permisos y entrar al chat compartido. Novedades reúne los cambios y la pregunta «¿Te alegra que ahora puedas revisar el código de NEXUS?». Puedes abrirla de nuevo desde la barra lateral. Solo se envía una respuesta si pulsas Sí o No.

Las 185 fichas proceden de guías. Todavía hace falta validar el rendimiento de esta versión con comparativas reproducibles en juegos comerciales. NEXUS no puede modificar todos los ajustes internos en plena partida.

El instalador requiere permisos de administrador y sustituye la instalación actual, incluida Dev. Para probar las fichas y comparar mediciones sin instalar, usa la herramienta Portable. Consulta [las instrucciones](BUILD.md) y [la privacidad](PRIVACY.md).

## License / Licencia

Copyright © 2026 Haitianleo and NEXUS contributors. See the [source inspection terms](LICENSE). See [NOTICE.md](NOTICE.md) for attribution and scope. Third-party components keep their own licenses. See [TERCEROS.md](TERCEROS.md) and [third-party notices](windows-agent/packaging/THIRD-PARTY-NOTICES.txt).
