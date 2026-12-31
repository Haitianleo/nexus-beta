# Contribute a game profile

Use the GitHub profile form to propose data. Do not submit copies of source code. Share the public game name, public Steam app number, game version, resolution, graphics preset, processor, GPU and a repeatable scene. Omit usernames, local paths, machine IDs, personal images and raw logs.

Run the same route at least three times per configuration after warm-up. Hold resolution, frame cap, upscaling and frame generation constant. Change one option. Report the average FPS, 1% low, frames over 50 ms per minute and visible differences per run. Include regressions and run-to-run variation. A guide estimate is not a verified benchmark.

Maintainers edit only the relevant entry in `windows-agent/nexus_agent/modules/game_config/settings_sheets.json`. The key is `steam:` followed by the public app number. Use an existing category. Each entry contains the graphics menu label, cost and visual impact on a scale from 1 to 3. Use null for an unknown visual impact. Only data is accepted. Commands, registry paths and executable content are not profile fields. The maintainer reviews proposals before inclusion. Run `python -B tools/check_public.py` and the tests in [BUILD.md](BUILD.md).

Only submit observations you are allowed to share. Keep third-party notices intact. Credit any guides by linking to them in the proposal. Do not copy guide text, copyrighted game assets or private data.

## En español

Propón una ficha con la plantilla de GitHub. Repite el mismo recorrido y cambia un solo ajuste. Indica la versión del juego, tu hardware, la resolución, los FPS medios, el 1 % bajo, los tirones y el impacto visual. Incluye resultados negativos. No adjuntes archivos de configuración, rutas de tu PC ni historiales personales. Las propuestas requieren revisión antes de entrar en el catálogo.
