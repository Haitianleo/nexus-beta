# Security

Please report suspected vulnerabilities privately to the maintainer using GitHub private vulnerability reporting when available. If it is unavailable, request a private contact channel without posting sensitive details. Never publish user logs, chat records, tokens or setup credentials.

Use only a reviewed source tag and compare the installer hash with its release. A matching hash checks file identity. It cannot certify safety. The Windows installer is unsigned. Review the service permissions, community host and privacy information before use.

For a public build, start with a clean checkout, verify the file inventory, scan for secrets, build in an isolated runner and inspect the exported archive. Do not include local configuration, history, production databases, user submissions, personal screenshots, local builds or signing keys in the source tree.
