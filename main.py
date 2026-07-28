"""
main.py - Programa principal de detección de movimiento a 2m con ZTE F6600P

MODOS:
  1. anchor (RECOMENDADO): --mode anchor --iface wlan0
     Usa tu propio laptop/RPi como ancla fija a 1.5-2m del router.
     No requiere telnet, es lo mas estable.

  2. telnet (directo router): --mode telnet --router-ip 192.168.1.1 --target-mac AA:BB:CC:DD:EE:FF
     Lee RSSI de un cliente conectado desde el router vía telnet.
     Requiere haber habilitado telnet previamente.

Ejemplo calibración + detección:
  python main.py --mode anchor --calibrate 30
  # Dejar habitacion vacia 30s, luego caminar cerca del router

  python main.py --mode telnet --router-ip 192.168.1.1 --target-mac 5A:3C:.. --calibrate 30

Dependencias: pip install -r requirements.txt
"""
import argparse
import time
import sys
from datetime import datetime
from detector import RSSIMotionDetector
from anchor_mode import get_rssi_auto
from zte_telnet_client import ZTEF6600PClient

def log_event(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

def run_anchor_mode(args):
    detector = RSSIMotionDetector(
        sample_rate_hz=args.rate,
        window_sec=args.window,
        cal_duration_sec=args.calibrate,
        drop_thresh_db=args.drop,
        var_factor=args.var_factor,
        std_thresh_db=args.std_thresh,
        strong_drop_thresh_db=args.strong_drop,
        cooldown_sec=args.cooldown
    )
    log_event(f"MODO ANCLA - Interfaz {args.iface} - Calibrando {args.calibrate}s SIN movimiento...")
    log_event("Coloca el dispositivo ancla a 1.5m del ZTE F6600P, linea de vision libre. No te muevas.")

    # opcional plot en vivo
    use_plot = args.plot
    if use_plot:
        try:
            import matplotlib.pyplot as plt
            from collections import deque
            plt.ion()
            fig, ax = plt.subplots(2,1, figsize=(10,6), sharex=True)
            rssi_hist = deque(maxlen=300)
            var_hist = deque(maxlen=300)
            line1, = ax[0].plot([], [], label='RSSI')
            line2, = ax[1].plot([], [], label='VAR', color='orange')
            ax[0].set_ylabel('RSSI dBm')
            ax[1].set_ylabel('Var')
            ax[1].set_xlabel('muestras')
            ax[0].legend(); ax[1].legend()
        except Exception as e:
            print(f"No plot: {e}")
            use_plot = False

    try:
        while True:
            rssi = get_rssi_auto(args.iface)
            if rssi is None:
                log_event("No se pudo leer RSSI, reintentando... (¿conectado al WiFi del ZTE?)")
                time.sleep(0.5)
                continue

            triggered, metrics = detector.update(rssi)

            if metrics.get("calibrating"):
                prog = metrics["progress"]*100
                print(f"\rCalibrando... {prog:.0f}% RSSI={rssi} dBm", end="", flush=True)
                if prog >= 99:
                    print("")
                time.sleep(1.0/args.rate)
                continue

            if metrics.get("waiting"):
                # buffer aun llenandose tras calibracion, no hay mean/var/std todavia
                if args.verbose:
                    print(f"\rRSSI {metrics['rssi']:.0f} (llenando ventana de analisis...)   ", end="", flush=True)
                time.sleep(1.0/args.rate)
                continue

            # display compacto
            if triggered:
                log_event(f"🚶 MOVIMIENTO DETECTADO a ~2m! RSSI={metrics['rssi']:.0f} drop={metrics['drop']:.1f}dB var={metrics['var']:.1f} std={metrics['std']:.1f} skew={metrics['skew']:.2f}")
                # aqui puedes disparar webhook, MQTT, sonido, etc.
                if args.webhook:
                    import urllib.request
                    try:
                        urllib.request.urlopen(args.webhook, timeout=1)
                    except:
                        pass
            else:
                # log cada 2 sec si quieres debug
                if args.verbose:
                    print(f"\rRSSI {metrics['rssi']:.0f} mean {metrics['mean']:.1f} drop {metrics['drop']:.1f} var {metrics['var']:.2f} std {metrics['std']:.2f} cand {metrics['candidate']}   ", end="", flush=True)

            if use_plot:
                rssi_hist.append(metrics['rssi'])
                var_hist.append(metrics['var'])
                line1.set_data(range(len(rssi_hist)), list(rssi_hist))
                line2.set_data(range(len(var_hist)), list(var_hist))
                ax[0].relim(); ax[0].autoscale_view()
                ax[1].relim(); ax[1].autoscale_view()
                plt.pause(0.01)

            time.sleep(1.0/args.rate)

    except KeyboardInterrupt:
        log_event("Saliendo...")
        sys.exit(0)


def run_telnet_mode(args):
    detector_map = {}  # mac -> detector
    client = ZTEF6600PClient(host=args.router_ip, telnet_user=args.telnet_user, telnet_pass=args.telnet_pass)

    log_event(f"MODO TELNET - Conectando a {args.router_ip}:23...")
    if not client.connect():
        log_event("Fallo conexion telnet. Asegura que habilitaste telnet con ZTETelnet o ZTE_router_unlock_tool")
        client.close()
        return

    log_event("Conectado. Buscando clientes...")
    # si no se especifica target-mac, usar el mas fuerte (el ancla)
    target_mac = args.target_mac.upper() if args.target_mac else None

    def get_or_create_detector(mac):
        if mac not in detector_map:
            detector_map[mac] = RSSIMotionDetector(
                sample_rate_hz=args.rate,
                window_sec=args.window,
                cal_duration_sec=args.calibrate,
                drop_thresh_db=args.drop,
                var_factor=args.var_factor,
                std_thresh_db=args.std_thresh,
                strong_drop_thresh_db=args.strong_drop,
                cooldown_sec=args.cooldown
            )
        return detector_map[mac]

    try:
        while True:
            rssi_map = client.get_rssi_map()
            if not rssi_map:
                print("\rNo se pudo leer lista de estaciones, reintentando... (prueba comandos manuales)", end="", flush=True)
                time.sleep(0.5)
                continue

            if target_mac is None:
                # elegir el de RSSI mas alto (mas cercano) como ancla
                # -30 es mejor que -80
                best_mac = max(rssi_map, key=lambda k: rssi_map[k])
                target_mac = best_mac
                log_event(f"Auto-seleccionado ancla: {target_mac} RSSI {rssi_map[target_mac]} dBm (el mas cercano)")
                log_event(f"Si no es el dispositivo que quieres, usa --target-mac para fijarlo. Clientes visibles: {rssi_map}")

            if target_mac not in rssi_map:
                if args.verbose:
                    print(f"\rTarget {target_mac} no en lista. Visibles: {rssi_map}   ", end="")
                time.sleep(1.0/args.rate)
                continue

            rssi = rssi_map[target_mac]
            detector = get_or_create_detector(target_mac)
            triggered, metrics = detector.update(rssi)

            if metrics.get("calibrating"):
                prog = metrics["progress"]*100
                print(f"\rCalibrando {target_mac}... {prog:.0f}% RSSI={rssi} dBm", end="", flush=True)
                time.sleep(1.0/args.rate)
                continue

            if triggered:
                log_event(f"🚶 MOVIMIENTO en {target_mac}! RSSI={metrics['rssi']:.0f} drop={metrics['drop']:.1f}dB var={metrics['var']:.1f}")

            elif args.verbose:
                print(f"\r[{target_mac}] RSSI {metrics['rssi']:.0f} mean {metrics['mean']:.1f} drop {metrics['drop']:.1f} var {metrics['var']:.2f}   ", end="")

            time.sleep(1.0/args.rate)

    except KeyboardInterrupt:
        log_event("Saliendo...")
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detector movimiento 2m con ZTE F6600P via RSSI")
    parser.add_argument("--mode", choices=["anchor", "telnet"], default="anchor", help="anchor=recomendado, telnet=directo router")
    parser.add_argument("--iface", default="wlan0", help="interfaz wifi para modo anchor (Linux)")
    parser.add_argument("--router-ip", default="192.168.1.1")
    parser.add_argument("--telnet-user", default="root", help="usuario telnet tras exploit")
    parser.add_argument("--telnet-pass", default="Zte521", help="pass telnet")
    parser.add_argument("--target-mac", default=None, help="MAC del dispositivo ancla para modo telnet")
    parser.add_argument("--calibrate", type=int, default=30, help="segundos calibracion sin movimiento")
    parser.add_argument("--rate", type=float, default=10.0, help="muestras por segundo")
    parser.add_argument("--window", type=float, default=2.0, help="ventana analisis segundos")
    parser.add_argument("--drop", type=float, default=4.0, help="caida dB para detectar")
    parser.add_argument("--var-factor", type=float, default=2.8)
    parser.add_argument("--std-thresh", type=float, default=2.2)
    parser.add_argument("--strong-drop", type=float, default=6.0, help="caida dB que cuenta SOLA sin exigir varianza (bloqueo estatico de LOS, ej. alguien quieto delante)")
    parser.add_argument("--cooldown", type=float, default=3.0)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--plot", action="store_true", help="mostrar grafica live")
    parser.add_argument("--webhook", default=None, help="URL a llamar al detectar movimiento")

    args = parser.parse_args()

    if args.mode == "anchor":
        run_anchor_mode(args)
    else:
        run_telnet_mode(args)
