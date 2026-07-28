"""
anchor_mode.py - Modo ANCLA (RECOMENDADO para 2 metros)
No necesitas telnet. Usas un dispositivo fijo conectado al ZTE F6600P
y mides su RSSI. Cuando una persona pasa entre el router y el ancla,
el RSSI cae y la varianza sube.

Este es el método usado por WiRSSI y la mayoria de papers RSSI-only.
Es 3x mas estable que leer desde el router.

En Linux: lee con 'iw dev <iface> link' o 'iw dev <iface> station dump'
En Windows: 'netsh wlan show interfaces'
En macOS: 'airport -I'

Funciona en cualquier laptop/Raspberry Pi.
"""
import subprocess
import re
import time
import platform
from typing import Optional

def get_local_rssi_linux(iface="wlan0") -> Optional[int]:
    # intentar iw
    try:
        out = subprocess.check_output(["iw", "dev", iface, "link"], text=True, stderr=subprocess.DEVNULL, timeout=1)
        # signal: -45 dBm
        m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
        if m:
            return int(m.group(1))
    except:
        pass
    try:
        out = subprocess.check_output(["iw", "dev", iface, "station", "dump"], text=True, stderr=subprocess.DEVNULL, timeout=1)
        m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
        if m:
            return int(m.group(1))
        m2 = re.search(r"signal avg:\s*(-?\d+)", out)
        if m2:
            return int(m2.group(1))
    except:
        pass
    # nmcli
    try:
        out = subprocess.check_output(["nmcli", "-f", "IN-USE,SIGNAL", "dev", "wifi"], text=True, stderr=subprocess.DEVNULL, timeout=1)
        for line in out.splitlines():
            if "*" in line:
                nums = re.findall(r"\d+", line)
                if nums:
                    sig = int(nums[-1])  # 0-100
                    # convertir a dBm aprox: -30 - (100 - sig)/2  ~ mapeo simple
                    return -30 - int((100 - sig) * 0.7)
    except:
        pass
    return None

def get_local_rssi_windows() -> Optional[int]:
    try:
        out = subprocess.check_output(["netsh", "wlan", "show", "interfaces"], text=True, encoding='utf-8', errors='ignore', timeout=2)
        m = re.search(r"Señal\s*:\s*(\d+)%", out) or re.search(r"Signal\s*:\s*(\d+)%", out, re.I)
        if m:
            perc = int(m.group(1))
            # conversion aproximada % -> dBm: 100% ~ -30, 50% ~ -70
            # formula: dBm = -100 + perc/2  aprox
            # mejor: tabla: 100%=-30, 0%=-95 => dBm = -95 + 0.65*perc
            return int(-95 + 0.65 * perc)
    except Exception as e:
        pass
    return None

_wdutil_warned = False
_wdutil_consecutive_fails = 0
_WDUTIL_FAIL_THRESHOLD = 5  # tras N fallos seguidos, asumimos wdutil roto (no transitorio) y probamos el lento

def get_local_rssi_macos_fast() -> Optional[int]:
    """wdutil: nativo de macOS, no requiere compilar nada. Necesita NOPASSWD en sudoers
    para /usr/bin/wdutil info, si no, sudo -n falla rapido en vez de colgarse."""
    global _wdutil_warned, _wdutil_consecutive_fails
    try:
        out = subprocess.check_output(
            ["sudo", "-n", "wdutil", "info"],
            text=True, stderr=subprocess.DEVNULL, timeout=2
        )
    except subprocess.TimeoutExpired:
        # fallo transitorio puntual - NO nos vamos al fallback lento, mejor perder esta muestra
        _wdutil_consecutive_fails += 1
        return None
    except subprocess.CalledProcessError:
        # -n hace que sudo falle inmediato si pide password, en vez de colgarse
        _wdutil_consecutive_fails += 1
        if not _wdutil_warned:
            print("[WARN] wdutil requiere password - configura NOPASSWD en sudoers (ver instrucciones).")
            _wdutil_warned = True
        return None
    except Exception:
        _wdutil_consecutive_fails += 1
        return None

    _wdutil_consecutive_fails = 0
    m = re.search(r"RSSI\s*:\s*(-?\d+)\s*dBm", out)
    if m:
        return int(m.group(1))
    return None

def get_local_rssi_macos_slow() -> Optional[int]:
    """Fallback: system_profiler. ~6s por llamada en la practica -> INUTIL para deteccion en tiempo real
    (un cruce de 1-2s puede no dejar ni una muestra). Solo se usa si wdutil falla de forma
    persistente (>= _WDUTIL_FAIL_THRESHOLD veces seguidas), no en un fallo puntual."""
    try:
        out = subprocess.check_output(
            ["system_profiler", "SPAirPortDataType"],
            text=True, stderr=subprocess.DEVNULL, timeout=10
        )
    except Exception:
        return None
    m = re.search(r"Signal\s*/\s*Noise:\s*(-?\d+)\s*dBm", out)
    if m:
        return int(m.group(1))
    return None

def get_local_rssi_macos() -> Optional[int]:
    r = get_local_rssi_macos_fast()
    if r is not None:
        return r
    if _wdutil_consecutive_fails >= _WDUTIL_FAIL_THRESHOLD:
        return get_local_rssi_macos_slow()
    return None  # fallo puntual: saltamos la muestra, NO bloqueamos 6s

def get_rssi_auto(iface="wlan0") -> Optional[int]:
    sys = platform.system()
    if sys == "Linux":
        return get_local_rssi_linux(iface)
    elif sys == "Windows":
        return get_local_rssi_windows()
    elif sys == "Darwin":
        return get_local_rssi_macos()
    else:
        return get_local_rssi_linux(iface)

if __name__ == "__main__":
    print("Probando lectura RSSI local (ancla)... Ctrl+C para salir")
    while True:
        r = get_rssi_auto()
        print(f"RSSI: {r} dBm" if r is not None else "No se pudo leer RSSI - revisa interfaz")
        time.sleep(0.5)
