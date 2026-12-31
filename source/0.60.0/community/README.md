# Community service · Sala y encuesta

The default client connects to one shared HTTPS room hosted on Cloudflare Workers with D1. It does not expose the local Windows agent. Joining the chat is optional. Only explicit Yes or No answers are sent to the shared poll. The shared service has a separate identity per poll and per chat participant. The nickname is visible in a message only when you post. Messages expire after seven days and votes after 90 days. The shared server removes expired records hourly. The public service has no administrative HTTP route.

The service implementation and schema are in `cloudflare/`. The private deployment configuration and the rate-limit secret are excluded. The owner uses a D1 binding named `DB`, a private `RATE_SEED`, rate limits for `READS` and `WRITES` and an hourly scheduled event. Moderation of the shared room is performed through the owner's private D1 console. The SQLite tools below manage only isolated local tests.

## Local testing for authorized maintainers

For a local test use `Community(data_dir, server=LOCAL)`, or set SERVER to the loopback endpoint in an isolated test build. Starting a local server by itself does not redirect an installed app. First install the community dependencies into a virtual environment outside the repository. The build environment in BUILD.md already includes them.

```powershell
$env:NEXUS_CHAT_DB = Join-Path $env:LOCALAPPDATA 'NexusCommunity\room.sqlite3'
python -B -m uvicorn community.server:factory --factory --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers
```

Select Community, choose a nickname and join. To test independently, use two separate application data directories on the same computer. Stop the server with Ctrl+C. Never upload the database. The vote uses an independent random identifier, and the server keeps one answer per identifier for the campaign window. Choosing Not now sends nothing. This poll is informal and cannot verify one vote per person. A new profile can obtain another identity.

## Operations

Use the host terminal with the same database path. There is no HTTP moderation console. For example, after inspecting a report, replace 42 with the message number.

```powershell
python -B -m community.manage "$env:NEXUS_CHAT_DB" reports
python -B -m community.manage "$env:NEXUS_CHAT_DB" dismiss 42
python -B -m community.manage "$env:NEXUS_CHAT_DB" delete 42
python -B -m community.manage "$env:NEXUS_CHAT_DB" ban 42
python -B -m community.manage "$env:NEXUS_CHAT_DB" purge
```

Choose one moderation action per report. A ban deletes that message and blocks that chat credential for seven days. A new local identity can bypass that ban. Run purge regularly, including when the room is inactive. The server limits sends per credential and requests per network address in memory. Use one application process for this SQLite preview. Do not log authorization headers or request bodies. Never expose the Windows agent. Use the local service for automated write tests.

## Español

La aplicación utiliza una sala compartida por HTTPS al entrar con un alias. El voto es opcional. El entorno de pruebas local usa una sala aislada y requiere seleccionar expresamente la dirección local. Las herramientas de moderación de SQLite solo operan sobre esa copia local.
