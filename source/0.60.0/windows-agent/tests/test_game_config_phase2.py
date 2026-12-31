"""Universal Game Configuration, fase 2: cambios reversibles y verificación real."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from nexus_agent.api.app import create_app
from nexus_agent.core.audit import AuditLog
from nexus_agent.core.module import ModuleRegistry
from nexus_agent.modules.game_config import ConfigError, GameConfigModule, GameConfigService, discovery, nvidia, verifier
from nexus_agent.modules.game_config import windows_prefs
from nexus_agent.modules.security_core.policy import required_scope

from test_game_config import FakeGame, make_unreal

INI = ("[ScalabilityGroups]\nsg.ShadowQuality=3\nsg.TextureQuality=2\n\n[/Script/MyGame.Settings]\n"
       "ResolutionSizeX=1920\nbUseVSync=True\nFrameRateLimit=0.000000\n")


class Library:
    def __init__(self, game):
        self.game, self.open = game, False

    def games(self):
        return [self.game]

    def get(self, game_id):
        if game_id != self.game.id:
            raise KeyError(game_id)
        return self.game

    def running(self):
        return {self.game.id: [{}]} if self.open else {}


class FakeNvidia:
    """Controlador de mentira: guarda los ajustes del perfil del juego en un diccionario."""

    def __init__(self, own_profile=True):
        self.profile, self.own = {}, own_profile

    def read(self, executables):
        return {"available": True, "has_own_profile": self.own, "profile_name": "Juego", "settings": [],
                "predefined_by_nvidia": True}

    def _state(self, key):
        return {"found": True, "value": self.profile.get(key, 5), "in_profile": key in self.profile}

    def write(self, executables, key, value):
        if not self.own:
            raise nvidia.NvidiaError("Este juego no tiene perfil propio en el controlador")
        if not nvidia.NvidiaProfiles.allowed(key, value):
            raise nvidia.NvidiaError("Ajuste o valor no admitido")
        before = self._state(key)
        self.profile[key] = value
        return {"key": key, "before": before, "after": self._state(key), "confirmed": True}

    def restore(self, executables, key, before):
        if before["in_profile"]:
            self.profile[key] = before["value"]
        else:
            self.profile.pop(key, None)
        return {"key": key, "after": self._state(key), "restored": True}


def world(tmp_path, anticheat=None, own_profile=True):
    install = make_unreal(tmp_path / "ue")
    home = tmp_path / "home"
    config = home / "AppData" / "Local" / "MyGame" / "Saved" / "Config" / "Windows"
    config.mkdir(parents=True)
    ini = config / "GameUserSettings.ini"
    ini.write_text(INI)
    locations = discovery.Locations(home=home, env={"LOCALAPPDATA": str(home / "AppData" / "Local"),
                                                    "APPDATA": str(home / "AppData" / "Roaming")})
    library = Library(FakeGame("steam-9", "My Game", install, anticheat))
    history, registry = [], {}

    def set_gpu(executable, preference):
        return windows_prefs.set_gpu_preference(executable, preference, reader=lambda: dict(registry),
                                                writer=lambda name, value: registry.pop(name, None) if value is None
                                                else registry.__setitem__(name, value))

    def restore(executable, before):
        return windows_prefs.restore_entry(executable, before, reader=lambda: dict(registry),
                                           writer=lambda name, value: registry.pop(name, None) if value is None
                                           else registry.__setitem__(name, value))

    fake_nvidia = FakeNvidia(own_profile)
    service = GameConfigService(
        library, tmp_path / "data", history=lambda game_id: list(history), locations=locations, nvidia=fake_nvidia,
        windows=lambda exes: {"available": True, "has_entry": False, "entry": None, "user_defaults": [],
                              "system": [], "note": ""},
        audit=AuditLog(tmp_path / "audit.jsonl"), windows_writer=(set_gpu, restore))
    return service, ini, library, history, fake_nvidia, registry


def samples(count, fps, start: datetime):
    # Simulated 1% at 0.8*fps, other frames chosen to preserve the requested mean.
    frames = {str(1250/fps): 2, str((200000/fps-2500/fps)/198): 198} if fps and fps > 0 else None
    return [{"ts": (start + timedelta(seconds=6 * i)).isoformat(), "fps": fps, "fps_1pct_low": fps * 0.8,
             "_frames": frames,
             "gpu_usage_percent": 96, "vram_used_bytes": 1, "vram_total_bytes": 2} for i in range(count)]


def test_value_validation_never_lets_odd_text_into_a_file():
    levels = {"0": "Bajo", "1": "Medio", "2": "Alto", "3": "Épico"}
    assert verifier.valid_value("3", "1", levels) and not verifier.valid_value("3", "9", levels)
    assert verifier.valid_value("True", "False", None) and not verifier.valid_value("True", "1", None)
    assert verifier.valid_value("1920", "2560", None) and verifier.valid_value("0.000000", "60.000000", None)
    for bad in ("", "1\n[Otra]", "2;x=1", "a" * 40, "abc"):
        assert not verifier.valid_value("3", bad, None), bad


def test_experiment_becomes_verified_only_after_the_game_kept_the_value(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    before_start = datetime.now(timezone.utc) - timedelta(minutes=30)
    history.extend(samples(20, 50.0, before_start))                 # medición de referencia: 50 FPS
    report = service.start_experiment("steam-9", "sg.ShadowQuality", "1")
    assert ini.read_text() == INI.replace("sg.ShadowQuality=3", "sg.ShadowQuality=1")   # una sola línea
    backup = tmp_path / "data" / "graphics" / "backups" / "steam-9" / "GameUserSettings.ini"
    assert backup.read_text() == INI                                # copia del original
    assert report["experiment"]["state"] == "ESPERANDO" and report["experiment"]["baseline"]["fps_avg"] == 50.0
    assert next(s for s in report["settings"] if s["key"] == "sg.ShadowQuality")["state"] == "MODIFICABLE"  # aún no

    with pytest.raises(ConfigError, match="Ya hay un experimento"):
        service.start_experiment("steam-9", "sg.TextureQuality", "1")   # nunca dos cambios a la vez

    library.open = True
    history.extend(samples(20, 62.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    assert service.report("steam-9")["experiment"]["state"] == "JUGANDO"

    library.open = False                                             # el juego se cerró y no tocó el valor
    done = service.report("steam-9")
    result = done["experiment"]
    # conservado Y con efecto medido: verificado (conservado sin efecto medido sería solo ACEPTADO)
    assert result["state"] == "CONCLUIDO" and result["result"] == "VERIFICADO" and result["kept"]
    assert result["fps_delta"] == 12.0 and result["effect"] == "sube los FPS"
    final = service.analyze("steam-9")
    setting = next(s for s in final["settings"] if s["key"] == "sg.ShadowQuality")
    assert setting["state"] == "VERIFICADO" and "50.0 antes, 62.0 después" in setting["evidence"]
    assert final["experiment"] is None and final["counts"]["VERIFICADO"] == 1


def test_experiment_marks_menu_only_when_the_game_overwrites_it(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    service.start_experiment("steam-9", "sg.ShadowQuality", "1")
    library.open = True
    history.extend(samples(15, 60.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    ini.write_text(INI)                                              # el juego pisa el archivo al salir
    library.open = False
    result = service.report("steam-9")["experiment"]
    assert result["result"] == "SOLO_MENU" and result["value_after_game"] == "3" and not result["kept"]
    assert result["effect"] == "sin medición suficiente"             # no había referencia: no se inventa
    setting = next(s for s in service.analyze("steam-9")["settings"] if s["key"] == "sg.ShadowQuality")
    assert setting["state"] == "SOLO_MENU" and "lo devolvió a 3" in setting["evidence"]
    with pytest.raises(ConfigError, match="ignora ese ajuste"):
        service.start_experiment("steam-9", "sg.ShadowQuality", "2")


def test_experiment_refusals_and_cancel(tmp_path):
    service, ini, library, _, _, _ = world(tmp_path)
    library.open = True
    with pytest.raises(ConfigError, match="está abierto"):
        service.start_experiment("steam-9", "sg.ShadowQuality", "1")
    library.open = False
    for key, value, message in (("sg.ShadowQuality", "3", "ya tiene ese valor"), ("sg.ShadowQuality", "7", "no admitido"),
                                ("NoExiste", "1", "no está en el catálogo"), ("bUseVSync", "quizá", "no admitido")):
        with pytest.raises(ConfigError, match=message):
            service.start_experiment("steam-9", key, value)
    assert ini.read_text() == INI
    service.start_experiment("steam-9", "bUseVSync", "False")
    assert "bUseVSync=False" in ini.read_text()
    assert service.cancel_experiment("steam-9")["experiment"] is None
    assert ini.read_text() == INI                                    # cancelar deja el archivo como estaba


def test_anticheat_game_needs_an_explicit_acknowledgement_for_its_file(tmp_path):
    service, ini, _, _, fake_nvidia, _ = world(tmp_path, anticheat="Easy Anti-Cheat")
    with pytest.raises(ConfigError, match="confirmación expresa"):
        service.start_experiment("steam-9", "sg.ShadowQuality", "1")
    assert ini.read_text() == INI
    service.set_nvidia("steam-9", "power_mode", 1)                   # el controlador no depende del antitrampas
    assert fake_nvidia.profile == {"power_mode": 1}
    service.start_experiment("steam-9", "sg.ShadowQuality", "1", anticheat_ack=True)
    assert "sg.ShadowQuality=1" in ini.read_text()


def test_nvidia_changes_remember_the_original_and_restore_it(tmp_path):
    service, _, _, _, fake_nvidia, _ = world(tmp_path)
    service.set_nvidia("steam-9", "power_mode", 1)
    report = service.set_nvidia("steam-9", "max_frame_rate", 120)
    service.set_nvidia("steam-9", "max_frame_rate", 90)              # segundo cambio: se sigue guardando el ORIGINAL
    assert fake_nvidia.profile == {"power_mode": 1, "max_frame_rate": 90}
    assert {c["key"] for c in report["applied"]["nvidia"]} == {"power_mode", "max_frame_rate"}
    for key, value in (("power_mode", 99), ("dlss_override", 1), ("max_frame_rate", 5)):
        with pytest.raises(ConfigError):
            service.set_nvidia("steam-9", key, value)
    service.restore_nvidia("steam-9", "max_frame_rate")
    assert fake_nvidia.profile == {"power_mode": 1}
    assert service.restore_nvidia("steam-9")["applied"]["nvidia"] == []
    assert fake_nvidia.profile == {}
    with pytest.raises(ConfigError, match="no ha cambiado"):
        service.restore_nvidia("steam-9")


def test_nvidia_without_own_profile_is_refused(tmp_path):
    service, _, _, _, fake_nvidia, _ = world(tmp_path, own_profile=False)
    with pytest.raises(ConfigError, match="perfil propio"):
        service.set_nvidia("steam-9", "power_mode", 1)
    assert fake_nvidia.profile == {} and service.analyze("steam-9")["can_write_nvidia"] is False


def test_windows_gpu_preference_keeps_the_rest_of_the_entry_and_restores(tmp_path):
    service, _, _, _, _, registry = world(tmp_path)
    exe = str(next((tmp_path / "ue").rglob("MyGame-Win64-Shipping.exe")))
    registry[exe] = "AutoHDREnable=1;AppStatus=0;"
    report = service.set_windows_gpu("steam-9", 2)
    assert registry[exe] == "AutoHDREnable=1;AppStatus=0;GpuPreference=2;"
    assert report["applied"]["windows"]["before"] == "AutoHDREnable=1;AppStatus=0;"
    service.set_windows_gpu("steam-9", 1)
    service.restore_windows("steam-9")
    assert registry[exe] == "AutoHDREnable=1;AppStatus=0;"           # vuelve al original, no al intermedio
    del registry[exe]
    service.set_windows_gpu("steam-9", 2)
    service.restore_windows("steam-9")
    assert exe not in registry                                       # no existía: se quita
    with pytest.raises(ConfigError):
        service.set_windows_gpu("steam-9", 7)


def test_api_needs_confirmation_and_graphics_scope(tmp_path):
    service, ini, _, _, _, _ = world(tmp_path)
    registry = ModuleRegistry()
    registry.register(GameConfigModule(service))
    client = TestClient(create_app(registry))
    base = "/api/v1/game_config/games/steam-9"
    assert client.post(f"{base}/experiment", json={"key": "sg.ShadowQuality", "value": "1"}).status_code == 400
    assert client.post(f"{base}/nvidia", json={"key": "power_mode", "value": 1}).status_code == 400
    assert ini.read_text() == INI
    ok = client.post(f"{base}/experiment", json={"key": "sg.ShadowQuality", "value": "1", "confirm": True})
    assert ok.status_code == 200 and ok.json()["experiment"]["state"] == "ESPERANDO"
    assert client.post(f"{base}/experiment", json={"key": "bUseVSync", "value": "False", "confirm": True}).status_code == 409
    assert client.post(f"{base}/experiment/cancel").json()["experiment"] is None
    for path in ("experiment", "experiment/cancel", "nvidia", "nvidia/restore", "windows", "windows/restore"):
        assert required_scope("POST", f"{base}/{path}") == "graphics"
    assert required_scope("POST", f"{base}/analyze") == "monitor"


def test_kept_without_a_measured_effect_is_accepted_not_verified(tmp_path):
    service, ini, library, history, _, _ = world(tmp_path)
    service.start_experiment("steam-9", "sg.ShadowQuality", "1")      # sin FPS de referencia
    library.open = True
    history.extend(samples(20, 60.0, datetime.now(timezone.utc) + timedelta(seconds=5)))
    library.open = False
    result = service.report("steam-9")["experiment"]
    assert result["kept"] and result["result"] == "ACEPTADO" and result["effect"] == "sin medición suficiente"
    report = service.analyze("steam-9")
    setting = next(s for s in report["settings"] if s["key"] == "sg.ShadowQuality")
    assert setting["state"] == "ACEPTADO" and report["counts"]["VERIFICADO"] == 0
    assert report["ladder"]["state"] == "ACEPTADO"                    # no llega a VERIFICADO ni a OPTIMIZADO
