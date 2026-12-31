"""Sensores de CPU, placa base y tarjetas gráficas AMD e Intel, leídos dentro del propio servicio.

Usa LibreHardwareMonitorLib (MPL-2.0) como biblioteca, cargada en este proceso
mediante pythonnet: no hay ningún programa ni ventana aparte. La biblioteca
accede al hardware con el controlador PawnIO (firmado por Microsoft), que debe
estar instalado; por eso este código solo da lecturas reales con privilegios.

Una lectura de 0 o negativa significa "sin acceso al sensor" y se devuelve como
None: nunca se muestra como temperatura.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

LIBRARY = "LibreHardwareMonitorLib.dll"
CPU_TEMPERATURE_ORDER = ("core (tctl/tdie)", "cpu package", "core average", "core max")
# Tarjetas gráficas (0.40). Tipos de hardware y nombres de sensor de LibreHardwareMonitor 0.9.6
# (HardwareType.cs, Gpu/AmdGpu.cs, Gpu/IntelDiscreteGpu.cs y Gpu/IntelIntegratedGpu.cs de esa versión,
# que ya trae las Intel dedicadas). Las NVIDIA las sigue leyendo el agente por NVML: aquí solo se
# nombran, sin pedirles nada.
GPU_TYPES = ("GpuAmd", "GpuIntel", "GpuNvidia")
GPU_SKIPPED = "GpuNvidia"
GPU_TEMPERATURE = "gpu core"
GPU_HOT_SPOT = "gpu hot spot"
GPU_FAN_CONTROL = "gpu fan"                      # sensor «Control»: tanto por ciento
GPU_POWER_ORDER = ("gpu total", "gpu package", "gpu power", "gpu ppt", "gpu core")


def pick_cpu_temperature(temperatures: list[dict]) -> float | None:
    """Sensor más representativo de la CPU; si no está, el más alto."""
    valid = {t["name"].lower(): t["value"] for t in temperatures if t["value"] is not None}
    for name in CPU_TEMPERATURE_ORDER:
        if name in valid:
            return valid[name]
    return max(valid.values()) if valid else None


def clean(sensor_type: str, value) -> float | None:
    if value is None:
        return None
    value = float(value)
    if sensor_type == "Temperature" and not 0 < value < 150:
        return None
    if sensor_type == "Power" and value <= 0:  # 0 W = sin acceso al contador de energía
        return None
    if sensor_type == "Fan" and value < 0:
        return None
    return round(value, 1)


def summarize_gpu(hardware: dict) -> dict:
    """Lo que se sabe de una tarjeta: temperatura del núcleo, punto caliente, ventilador y consumo.
    Lo que la tarjeta no da se queda en None."""
    sensors = hardware.get("sensors") or []

    def pick(kind: str, names: tuple[str, ...]):
        valid = {s["name"].lower(): s["value"] for s in sensors if s["type"] == kind and s["value"] is not None}
        return next((valid[name] for name in names if name in valid), None)

    fans = [s["value"] for s in sensors if s["type"] == "Fan" and s["value"] is not None]
    return {"name": hardware["name"], "type": hardware["type"],
            "temperature_c": pick("Temperature", (GPU_TEMPERATURE,)),
            "hot_spot_c": pick("Temperature", (GPU_HOT_SPOT,)),
            "fan_rpm": fans[0] if fans else None,
            "fan_percent": pick("Control", (GPU_FAN_CONTROL,)),
            "power_watts": pick("Power", GPU_POWER_ORDER)}


def summarize(hardware: list[dict]) -> dict:
    """Convierte la lista cruda de hardware/sensores en lo que consume el agente."""
    cpu = next((h for h in hardware if h["type"] == "Cpu"), None)
    cpu_temps = [s for s in (cpu["sensors"] if cpu else []) if s["type"] == "Temperature"]
    cpu_power = next((s["value"] for s in (cpu["sensors"] if cpu else [])
                      if s["type"] == "Power" and s["name"].lower() == "package"), None)
    board = next((h for h in hardware if h["type"] == "Motherboard"), None)
    board_sensors = [s for h in hardware if h["type"] in ("Motherboard", "SuperIO")
                     for s in h["sensors"]]
    return {
        "cpu": {
            "name": cpu["name"] if cpu else None,
            "temperature_c": pick_cpu_temperature(cpu_temps),
            "temperatures": [{"name": s["name"], "value": s["value"]} for s in cpu_temps],
            "package_power_watts": cpu_power,
        },
        "motherboard": {
            "name": board["name"] if board else None,
            "temperatures": [{"name": s["name"], "value": s["value"]}
                             for s in board_sensors if s["type"] == "Temperature"
                             and s["value"] is not None],
            "fans": [{"name": s["name"], "rpm": s["value"]}
                     for s in board_sensors if s["type"] == "Fan" and s["value"] is not None],
        },
        # Tarjetas gráficas, en el orden en que las da la biblioteca (para emparejar dos iguales).
        "gpus": [summarize_gpu(h) for h in hardware if h["type"] in GPU_TYPES],
    }


class LhmSensors:
    def __init__(self, library_dir: Path) -> None:
        self.library_dir = Path(library_dir)
        self._computer = None
        self._lock = threading.Lock()
        self.error: str | None = None
        self.gpu_error: str | None = None       # si la biblioteca no pudo abrirse con las tarjetas gráficas

    def _open(self):
        library = self.library_dir / LIBRARY
        if not library.is_file():
            raise FileNotFoundError(f"Falta la biblioteca de sensores: {library}")
        from pythonnet import load

        load("netfx")  # la biblioteca es .NET Framework 4.7.2, incluido en Windows 10/11
        import clr

        if str(self.library_dir) not in sys.path:
            sys.path.append(str(self.library_dir))
        clr.AddReference(str(library))
        from LibreHardwareMonitor.Hardware import Computer

        def opened(with_gpus: bool):
            computer = Computer()
            computer.IsCpuEnabled = True
            computer.IsMotherboardEnabled = True
            computer.IsGpuEnabled = with_gpus    # temperatura, ventilador y consumo de las AMD e Intel
            computer.Open()
            return computer

        try:
            computer = opened(True)
            self.gpu_error = None
        except Exception as exc:                 # antes que quedarse sin CPU ni placa, se abre como siempre
            self.gpu_error = f"{type(exc).__name__}: {exc}"
            computer = opened(False)
        return computer

    @staticmethod
    def _dump(hardware, kind: str) -> dict:
        if kind == GPU_SKIPPED:                  # las NVIDIA las lee el agente por NVML, como siempre
            return {"type": kind, "name": str(hardware.Name), "sensors": []}
        hardware.Update()
        return {
            "type": kind,
            "name": str(hardware.Name),
            "sensors": [
                {"type": str(s.SensorType), "name": str(s.Name),
                 "value": clean(str(s.SensorType), s.Value)}
                for s in hardware.Sensors
            ],
        }

    def read(self) -> dict:
        with self._lock:
            try:
                if self._computer is None:
                    self._computer = self._open()
                hardware = []
                for hw in self._computer.Hardware:
                    hardware.append(self._dump(hw, str(hw.HardwareType)))
                    for sub in hw.SubHardware:
                        hardware.append(self._dump(sub, str(sub.HardwareType)))
                self.error = None
            except Exception as exc:  # la biblioteca .NET puede lanzar cualquier cosa
                self.error = f"{type(exc).__name__}: {exc}"
                self._computer = None
                return {"available": False, "detail": self.error}
        return {"available": True, **summarize(hardware)}

    # ---- control de ventiladores (salidas PWM del chip de la placa)

    def _control_sensors(self):
        if self._computer is None:
            self._computer = self._open()
        found = []
        for hw in self._computer.Hardware:
            if str(hw.HardwareType) in GPU_TYPES:
                continue                         # el ventilador de una gráfica no se toca: solo los de la placa
            for item in [hw, *hw.SubHardware]:
                for sensor in item.Sensors:
                    if str(sensor.SensorType) == "Control" and sensor.Control is not None:
                        found.append(sensor)
        return found

    def controls(self) -> list[dict]:
        """Ventiladores cuya velocidad puede fijar la placa por software."""
        with self._lock:
            result = []
            for sensor in self._control_sensors():
                sensor.Hardware.Update()
                result.append({"id": str(sensor.Identifier), "name": str(sensor.Name),
                               "percent": clean("Control", sensor.Value),
                               "mode": str(sensor.Control.ControlMode)})
            return result

    def set_control(self, control_id: str, percent: int) -> None:
        percent = max(40, min(100, int(percent)))  # nunca por debajo del 40 %
        with self._lock:
            for sensor in self._control_sensors():
                if str(sensor.Identifier) == control_id:
                    sensor.Control.SetSoftware(float(percent))
                    return
        raise KeyError(control_id)

    def release_controls(self, control_ids) -> None:
        """Devuelve esos ventiladores al control automático de la placa."""
        wanted = set(control_ids)
        with self._lock:
            if self._computer is None:
                return
            for sensor in self._control_sensors():
                if str(sensor.Identifier) in wanted:
                    sensor.Control.SetDefault()

    def close(self) -> None:
        with self._lock:
            if self._computer is not None:
                try:
                    self._computer.Close()
                finally:
                    self._computer = None
