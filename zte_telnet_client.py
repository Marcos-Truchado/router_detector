"""
zte_telnet_client.py - Cliente para ZTE ZXHN F6600P
Intenta habilitar telnet y leer RSSI de clientes asociados.

Herramientas base:
- ZTETelnet: Turn on Telnet service of a ZTE router or ONU. usage: ztel.py [-h] [-s] [-u <user>] [-p <pass>] [address]
- ZTE_router_unlock_tool: This tool can be used to unlock most ZTE ONU/ONT routers and obtain a completely functional root shell via telnet on port 23. It works by exploiting factory_mode_auth

Comandos probados en F660/F6600P para listar estaciones:
  wlan show all
  wlan show sta info
  sendcmd 1 DB p UserInfo
  sendcmd 1 DB p WLANAssociatedDevice
  wl -i wl0 assoclist + wl -i wl0 rssi <mac>
  wl -i wl1 assoclist
  cat /proc/wlan/...
  iwinfo / wlanconfig
El cliente prueba todos en orden y parsea con regex.
"""
import telnetlib
import time
import re
import socket
from typing import Dict, Optional, List

class ZTEF6600PClient:
    def __init__(self, host="192.168.1.1", telnet_user="root", telnet_pass="Zte521", timeout=5):
        self.host = host
        self.user = telnet_user
        self.passw = telnet_pass
        self.timeout = timeout
        self.tn: Optional[telnetlib.Telnet] = None

    def connect(self) -> bool:
        try:
            self.tn = telnetlib.Telnet(self.host, 23, self.timeout)
            # algunos firmwares piden login:
            # esperar login prompt
            time.sleep(0.5)
            data = self.tn.read_very_eager().decode(errors='ignore').lower()
            # print debug
            # print("banner:", data)
            if "login" in data or "user" in data:
                self.tn.write((self.user + "\n").encode())
                time.sleep(0.3)
            if "password" in self.tn.read_very_eager().decode(errors='ignore').lower() or True:
                # enviar pass siempre
                self.tn.write((self.passw + "\n").encode())
                time.sleep(0.5)
            # limpiar
            self.tn.read_very_eager()
            return True
        except Exception as e:
            print(f"[ZTE] Error conectando telnet {self.host}:23 -> {e}")
            return False

    def exec(self, cmd: str) -> str:
        if not self.tn:
            return ""
        try:
            self.tn.write((cmd + "\n").encode())
            time.sleep(0.4)
            out = self.tn.read_very_eager().decode(errors='ignore')
            # algunos requieren read_until con timeout
            # segundo read
            time.sleep(0.2)
            out += self.tn.read_very_eager().decode(errors='ignore')
            return out
        except Exception as e:
            return f"ERR {e}"

    def get_rssi_map(self) -> Dict[str, int]:
        """
        Retorna {mac: rssi}
        """
        cmds = [
            "wlan show sta info",
            "wlan show all",
            "wl -i wl0 assoclist",
            "wl -i wl1 assoclist",
            "sendcmd 1 DB p WLANAssociatedDevice",
            "sendcmd 1 DB p UserInfo",
            "cat /proc/wlan/ath0/sta_info 2>/dev/null; cat /proc/wlan/ath1/sta_info 2>/dev/null",
            "iwinfo wlan0 assoclist 2>/dev/null; iwinfo wlan1 assoclist 2>/dev/null",
            "wlanconfig ath0 list sta 2>/dev/null; wlanconfig ath1 list sta 2>/dev/null",
        ]
        full_output = ""
        for c in cmds:
            out = self.exec(c)
            full_output += "\n" + out
            # parse incremental
            m = self._parse_rssi(out)
            if m:
                # si ya tenemos datos, si el comando es assoclist, necesitamos segundo paso para rssi
                if "assoclist" in c and not m:
                    continue
                # si es assoclist, intentar obtener rssi por mac
                if "assoclist" in c:
                    macs = re.findall(r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", out)
                    rssi_map = {}
                    for mac in macs:
                        r_out = self.exec(f"wl -i wl0 rssi {mac}")
                        r = self._parse_single_rssi(r_out)
                        if r is not None:
                            rssi_map[mac] = r
                        else:
                            # intentar wl1
                            r_out2 = self.exec(f"wl -i wl1 rssi {mac}")
                            r2 = self._parse_single_rssi(r_out2)
                            if r2 is not None:
                                rssi_map[mac] = r2
                    if rssi_map:
                        return rssi_map
                else:
                    if m:
                        return m

        # ultimo intento parse global
        return self._parse_rssi(full_output)

    def _parse_rssi(self, text: str) -> Dict[str, int]:
        """
        Busca patrones tipo MAC ... -45 dBm o RSSI: -60
        """
        result = {}
        # patron 1: mac y rssi en misma linea
        # Ej: AA:BB:CC:DD:EE:FF  -45  ...
        for line in text.splitlines():
            # buscar mac
            mac_match = re.search(r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", line)
            if not mac_match:
                continue
            mac = mac_match.group(0).upper()
            # buscar rssi: numero negativo entre -20 y -95
            rssi_match = re.search(r"(-?\d{2,3})\s*dBm", line)
            if not rssi_match:
                # buscar rssi sin dBm, ej: RSSI -45
                rssi_match = re.search(r"RSSI[:=\s]*(-?\d{2,3})", line, re.I)
            if not rssi_match:
                # buscar cualquier -XX en linea despues de mac
                nums = re.findall(r"-\d{2,3}", line)
                if nums:
                    try:
                        v = int(nums[-1])
                        if -95 <= v <= -10:
                            result[mac] = v
                            continue
                    except:
                        pass
            if rssi_match:
                try:
                    v = int(rssi_match.group(1))
                    if -95 <= v <= -10 or -20 <= v <= 0:  # algunos firmwares reportan 0-100
                        # convertir si es positivo 0-100 -> dBm aprox
                        if v >= 0:
                            v = v - 100
                        result[mac] = v
                except:
                    pass
        return result

    def _parse_single_rssi(self, text: str) -> Optional[int]:
        m = re.search(r"(-?\d{2,3})\s*dBm", text)
        if not m:
            m = re.search(r"rssi[:=\s]*(-?\d+)", text, re.I)
        if m:
            try:
                v = int(m.group(1))
                if v >= 0:
                    v = v - 100
                if -95 <= v <= -20:
                    return v
            except:
                return None
        # buscar numero suelto
        nums = re.findall(r"-\d{2,3}", text)
        if nums:
            try:
                v = int(nums[0])
                if -95 <= v <= -10:
                    return v
            except:
                pass
        return None

    def close(self):
        if self.tn:
            try:
                self.tn.close()
            except:
                pass


def enable_telnet_helper():
    """
    Imprime instrucciones para habilitar telnet en F6600P
    """
    print("""
=== HABILITAR TELNET EN ZTE F6600P ===

Opcion 1 - ZTETelnet (mas simple):
  git clone https://github.com/MikeWang000000/ZTETelnet
  cd ZTETelnet
  python3 ztel.py -u admin -p <tu_pass_router> 192.168.1.1
  # Esto activa telnet en puerto 23

Opcion 2 - ZTE_router_unlock_tool (para firmwares bloqueados Orange/Livebox):
  git clone https://github.com/SahilB69/ZTE_router_unlock_tool
  cd ZTE_router_unlock_tool
  pip3 install -r requirements.txt
  python3 zte_factory_mode.py --user admin --pass <tu_pass> --ip 192.168.1.1 --port 80 telnet open
  # Te dara usuario/pass aleatorio tipo root / Zte521 o similar

Luego prueba: telnet 192.168.1.1 23
Login: root / Zte521  o admin / admin  o el que te genere la herramienta

Si tu ISP lo tiene bloqueado, usa la IP 192.168.1.1 con usuario telecomadmin.

""")

if __name__ == "__main__":
    enable_telnet_helper()
    cli = ZTEF6600PClient()
    if cli.connect():
        print("[*] Conectado, leyendo...")
        for i in range(5):
            print(cli.get_rssi_map())
            time.sleep(1)
    cli.close()
