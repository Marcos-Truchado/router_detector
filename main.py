"""
main.py - Sistema de detección de presencia/intrusos por RSSI (modo ancla)

Requisitos: solo tu portátil (o una Raspberry Pi más adelante) conectado por
WiFi al ZTE F6600P. No requiere nada especial del router.

Modos:
  detect   - modo normal: calibra y detecta en tiempo real.
  capture  - graba RSSI crudo a SQLite durante N segundos, sin detectar nada.
             Úsalo para conseguir datos reales de tu piso (casa vacía Y con
             alguien cruzando) antes de fiarte de ningún threshold.

Ejemplos:
  python3 main.py --mode detect --calibrate 30 --verbose
  python3 main.py --mode detect --calibrate 30 --webhook https://tu-servidor/alerta
  python3 main.py --mode capture --seconds 300 --label casa_vacia
"""
import argparse
import sqlite3
import sys
import time
from datetime import datetime

from detector import RSSIMotionDetector
from anchor_mode import get_rssi_auto
from notifier import Notifier

DB_PATH = "intrusion_events.db"


def _db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS events (
            ts REAL, time_str TEXT, kind TEXT, rssi REAL, drop_db REAL,
            confidence REAL, reason TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS raw_capture (
            ts REAL, time_str TEXT, rssi REAL, label TEXT
        )"""
    )
    conn.commit()
    return conn


def _log_event(conn, kind, metrics):
    now = time.time()
    conn.execute(
        "INSERT INTO events VALUES (?,?,?,?,?,?,?)",
        (now, datetime.now().isoformat(timespec="seconds"), kind,
         metrics.get("rssi"), metrics.get("drop"), metrics.get("confidence"),
         metrics.get("reason")),
    )
    conn.commit()


def run_detect(args):
    conn = _db_connect()
    notifier = Notifier(webhook_url=args.webhook,
                         telegram_token=args.telegram_token,
                         telegram_chat_id=args.telegram_chat_id) if (
        args.webhook or (args.telegram_token and args.telegram_chat_id)
    ) else None

    detector = RSSIMotionDetector(
        sample_rate_hz=args.rate,
        window_sec=args.window,
        cal_duration_sec=args.calibrate,
        drop_thresh_db=args.drop,
        var_factor=args.var_factor,
        std_thresh_db=args.std,
        strong_drop_thresh_db=args.strong_drop,
        cooldown_sec=args.cooldown,
        min_motion_duration_sec=args.min_motion,
    )

    print(f"🛡️  Iniciando detección — calibrando {args.calibrate}s. Casa debe estar VACÍA ahora.")
    consecutive_misses = 0
    was_calibrating = True

    try:
        while True:
            rssi = get_rssi_auto(args.iface)
            if rssi is None:
                consecutive_misses += 1
                if consecutive_misses in (10, 50) or consecutive_misses % 200 == 0:
                    print(f"[WARN] {consecutive_misses} lecturas fallidas seguidas. "
                          f"Revisa NOPASSWD de wdutil o conexión WiFi.")
                time.sleep(1.0 / args.rate)
                continue
            consecutive_misses = 0

            triggered, metrics = detector.update(rssi)

            if metrics.get("calibrating"):
                prog = metrics["progress"] * 100
                print(f"\rCalibrando... {prog:.0f}% (RSSI={rssi} dBm)   ", end="", flush=True)
                time.sleep(1.0 / args.rate)
                continue

            if was_calibrating:
                # Cierra la línea de progreso ANTES del mensaje [CAL] Baseline,
                # que si no queda pegado en la misma línea (parecía que todo
                # salía "de golpe" en vez de en vivo).
                print()
                was_calibrating = False
                print(f"✅ Calibración completa. Vigilando en tiempo real "
                      f"(ventana={args.window}s, min-motion={args.min_motion}s)...")

            if triggered:
                metrics["time_str"] = datetime.now().strftime("%H:%M:%S")
                print(f"\n🚨 INTRUSO DETECTADO {metrics['time_str']} | "
                      f"RSSI={metrics['rssi']:.1f} caída={metrics['drop']:.1f}dB "
                      f"conf={metrics['confidence']}% motivo={metrics['reason']}")
                _log_event(conn, "INTRUSION", metrics)
                if notifier:
                    notifier.send(metrics)
                if args.beep:
                    print("\a", end="", flush=True)
            elif args.verbose and not metrics.get("waiting"):
                print(f"\rRSSI={metrics['rssi']:.1f} drop={metrics['drop']:.1f} "
                      f"std={metrics['std']:.2f} conf={metrics['confidence']}%   ",
                      end="", flush=True)

            time.sleep(1.0 / args.rate)

    except KeyboardInterrupt:
        print("\nSistema detenido manualmente.")
        conn.close()
        sys.exit(0)


def run_capture(args):
    """Graba RSSI crudo, sin detectar nada, para validar thresholds con datos reales."""
    conn = _db_connect()
    print(f"📼 Capturando RSSI durante {args.seconds}s con label='{args.label}'. "
          f"No se detecta nada, solo se graba en {DB_PATH} (tabla raw_capture).")
    t0 = time.time()
    n = 0
    try:
        while time.time() - t0 < args.seconds:
            rssi = get_rssi_auto(args.iface)
            now = time.time()
            if rssi is not None:
                conn.execute(
                    "INSERT INTO raw_capture VALUES (?,?,?,?)",
                    (now, datetime.now().isoformat(timespec="seconds"), rssi, args.label),
                )
                n += 1
                if n % (args.rate * 5) == 0:
                    conn.commit()
                    print(f"\r{n} muestras grabadas...", end="", flush=True)
            time.sleep(1.0 / args.rate)
    except KeyboardInterrupt:
        pass
    finally:
        conn.commit()
        conn.close()
        print(f"\nCaptura terminada: {n} muestras en {DB_PATH}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detección de presencia/intrusos por RSSI (modo ancla)")
    parser.add_argument("--mode", choices=["detect", "capture"], default="detect")
    parser.add_argument("--iface", default="en0", help="Interfaz WiFi (irrelevante en macOS, se ignora)")
    parser.add_argument("--rate", type=float, default=10.0, help="Muestras por segundo")
    parser.add_argument("--window", type=float, default=2.0, help="Ventana de análisis (s)")
    parser.add_argument("--calibrate", type=float, default=30.0, help="Segundos de calibración")
    parser.add_argument("--drop", type=float, default=4.0)
    parser.add_argument("--var-factor", type=float, default=2.8)
    parser.add_argument("--std", type=float, default=2.2)
    parser.add_argument("--strong-drop", type=float, default=6.0)
    parser.add_argument("--cooldown", type=float, default=3.0)
    parser.add_argument("--min-motion", type=float, default=0.6,
                         help="Segundos que el candidato debe sostenerse antes de disparar. "
                              "Bajarlo (p.ej. 0.2-0.3) da alertas más rápidas pero más sensibles al ruido.")
    parser.add_argument("--verbose", action="store_true", default=True)
    parser.add_argument("--webhook", default=None, help="URL para POST JSON al detectar")
    parser.add_argument("--telegram-token", default=None)
    parser.add_argument("--telegram-chat-id", default=None)
    parser.add_argument("--beep", action="store_true", help="Pitido de terminal al detectar")
    parser.add_argument("--seconds", type=int, default=300, help="[capture] duración")
    parser.add_argument("--label", default="sin_etiquetar", help="[capture] etiqueta del escenario")

    args = parser.parse_args()

    if args.mode == "detect":
        run_detect(args)
    else:
        run_capture(args)