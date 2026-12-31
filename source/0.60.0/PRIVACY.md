# Privacy and permissions · Privacidad y permisos

| Feature | What happens |
| --- | --- |
| Discovery and measurements | Game paths, settings, hardware, measurements and backups are handled locally. The desktop connects to the agent on this PC. Changing a setting depends on game support and permissions. |
| Windows service | Setup registers NexusService with automatic startup for sensor readings, FPS and compatible fan controls. Uninstall removes the service. Backups can remain on disk. |
| Updates, covers and compatibility | GitHub hosts release information and compatibility lists. The app can request covers from game services. A server sees the network address of the requesting client. Disabling statistics does not disable these connections. |
| Usage statistics | The installer offers an unchecked choice on a new installation. Updates preserve the existing choice. With permission, an installation ID, version, edition, setup confirmation, activity pings every five minutes and selected events go to the statistics service. Review the client in windows-agent/nexus_desktop/bridge.py. The private administration dashboard and database are excluded. |
| Diagnostics | The app can create a local export at your request. Check its game list and contents before sharing. Never attach private exports to public issues. |
| Chat | The shared Cloudflare room checks for updates while open. Messages are shared with everyone who joins the same server. The app uses a random local identity, nickname and public tag. Anyone can choose a similar nickname. No contacts or game library are sent to the room. |
| Poll | Yes or No sends the answer and an independent random credential. Not now / Ahora no dismisses the invitation locally. Viewing results requests totals. This does not count unique people. |
| Portable viewer | The offline page processes the files you select in its own tab. It has no upload, statistics or update client. |

Chat and survey credentials are stored locally in `community-v1.json` under the app data directory. Keep that file private. The host stores hashed identifiers. Messages and reports expire after seven days and votes after 90 days. Expired rows are hidden at query time. The Cloudflare service schedules hourly cleanup. Local test operators should run the documented purge task. A server operator must also limit logs and backups. The server receives network addresses. This is a public room, not an encrypted private messenger.

## Español

Revisa **Comunidad → Transparencia** y **Ajustes → Privacidad** antes de activar las estadísticas. En la instalación nueva son opcionales y vienen desmarcadas. La aplicación puede consultar actualizaciones, compatibilidad y portadas independientemente de esa elección. La sala y la encuesta usan identificadores diferentes al de estadísticas. Los votos no equivalen a personas únicas.

Los mensajes son visibles para los participantes y caducan a los siete días. Los votos caducan a los 90 días. El servidor compartido ejecuta una limpieza cada hora. El voto es opcional. «Ahora no» cierra el aviso sin enviar ninguna respuesta. No compartas archivos privados ni información personal. El visor Portable funciona sin conexión y procesa los archivos elegidos en tu navegador.

Ko-fi and PayPal open in the default browser only on request. Payments are handled there. NEXUS saves reminder preferences on the PC and receives no card or bank details. The reminder is optional and can be permanently dismissed.
