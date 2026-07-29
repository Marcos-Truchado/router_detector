"""
anchor_mode.py - Lectura de RSSI LOCAL (modo ancla)

IMPORTANTE: esto NO habla con el router. Lee el RSSI que tu propio equipo
(portátil/Raspberry Pi) mide de su conexión WiFi hacia el router. Por eso
funciona con un ZTE F6600P completamente de fábrica, sin telnet, sin
factory_mode_auth, sin desbloqueo de ningún tipo: el router no necesita
soportar nada especial, solo estar emitiendo WiFi como cualquier router.

macOS (tu caso, MacBook Air): usa `wdutil info`, que requiere sudo. Para no
bloquear el loop en tiempo real con un prompt de contraseña, necesitas una
regla NOPASSWD específica para ese comando exacto:

    sudo visudo
    # añade al final (sustituye por tu usuario):
    tu_usuario ALL=(root) NOPASSWD: /usr/bin/wdutil info

Si falla una vez de forma puntual, se descarta esa muestra (no se bloquea).
Solo si falla varias veces seguidas se prueba el fallback lento
(`system_profiler`, ~6s por llamada — inútil para detectar un cruce de 1-2s,
pero mejor que nada si wdutil se rompe de verdad).
"""
import platform
import re
import subprocess
import time
from typing import Optional

_wdutil_warned = False
_wdutil_consecutive_fails = 0
_WDUTIL_FAIL_THRESHOLD = 5


def get_local_rssi_macos_fast() -> Optional[int]:
    global _wdutil_warned, _wdutil_consecutive_fails
    try:
        out = subprocess.check_output(
            ["sudo", "-n", "wdutil", "info"],
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        )
    except subprocess.TimeoutExpired:
        _wdutil_consecutive_fails += 1
        return None
    except subprocess.CalledProcessError:
        _wdutil_consecutive_fails += 1
        if not _wdutil_warned:
            print("[WARN] wdutil pide password. Configura NOPASSWD en sudoers (ver cabecera de este archivo).")
            _wdutil_warned = True
        return None
    except Exception:
        _wdutil_consecutive_fails += 1
        return None

    _wdutil_consecutive_fails = 0
    m = re.search(r"RSSI\s*:\s*(-?\d+)\s*dBm", out)
    return int(m.group(1)) if m else None


def get_local_rssi_macos_slow() -> Optional[int]:
    try:
        out = subprocess.check_output(
            ["system_profiler", "SPAirPortDataType"],
            text=True, stderr=subprocess.DEVNULL, timeout=10,
        )
    except Exception:
        return None
    m = re.search(r"Signal\s*/\s*Noise:\s*(-?\d+)\s*dBm", out)
    return int(m.group(1)) if m else None


def get_local_rssi_macos() -> Optional[int]:
    r = get_local_rssi_macos_fast()
    if r is not None:
        return r
    if _wdutil_consecutive_fails >= _WDUTIL_FAIL_THRESHOLD:
        return get_local_rssi_macos_slow()
    return None


def get_local_rssi_linux(iface: str = "wlan0") -> Optional[int]:
    try:
        out = subprocess.check_output(
            ["iw", "dev", iface, "link"], text=True, stderr=subprocess.DEVNULL, timeout=1
        )
        m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["iw", "dev", iface, "station", "dump"], text=True, stderr=subprocess.DEVNULL, timeout=1
        )
        m = re.search(r"signal:\s*(-?\d+)\s*dBm", out) or re.search(r"signal avg:\s*(-?\d+)", out)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["nmcli", "-f", "IN-USE,SIGNAL", "dev", "wifi"], text=True, stderr=subprocess.DEVNULL, timeout=1
        )
        for line in out.splitlines():
            if "*" in line:
                nums = re.findall(r"\d+", line)
                if nums:
                    sig_pct = int(nums[-1])
                    return -30 - int((100 - sig_pct) * 0.7)  # aproximación %, no exacta
    except Exception:
        pass
    return None


def get_local_rssi_windows() -> Optional[int]:
    try:
        out = subprocess.check_output(
            ["netsh", "wlan", "show", "interfaces"], text=True, encoding="utf-8", errors="ignore", timeout=2
        )
        m = re.search(r"Se[ñn]al\s*:\s*(\d+)%", out) or re.search(r"Signal\s*:\s*(\d+)%", out, re.I)
        if m:
            perc = int(m.group(1))
            return int(-95 + 0.65 * perc)  # aproximación %, no exacta
    except Exception:
        pass
    return None


def get_rssi_auto(iface: str = "en0") -> Optional[int]:
    system = platform.system()
    if system == "Darwin":
        return get_local_rssi_macos()
    if system == "Linux":
        return get_local_rssi_linux(iface)
    if system == "Windows":
        return get_local_rssi_windows()
    return None


if __name__ == "__main__":
    print("Probando lectura RSSI local (ancla)... Ctrl+C para salir")
    try:
        while True:
            r = get_rssi_auto()
            print(f"RSSI: {r} dBm" if r is not None else "No se pudo leer RSSI esta muestra")
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
