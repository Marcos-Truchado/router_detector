"""
detector.py - Core de detección de movimiento/presencia por RSSI

Base: wifi_k (el detector más consistente de los tres prototipos evaluados).
Mejoras añadidas en esta fusión:
  - calibrate_step() ahora comprueba si el ruido de baseline es demasiado alto
    para los thresholds configurados y lo avisa ANTES de arrancar, en vez de
    generar falsos positivos/negativos silenciosos.
  - Métrica `confidence` (0-100) simple y explicable, en vez de solo True/False,
    para que puedas ver "qué tan seguro" está el detector, no solo si dispara.
  - Sin capas de fusión bayesiana estilo wifi_m: ese diseño no está validado
    con datos reales (ver nota más abajo), así que no se copia hasta que se
    demuestre necesario con datos de tu piso.

Método: RSSI-only, inspirado en WiRSSI y en "Detection of presence and number
of persons by a Wi-Fi signal: a practical RSSI-based approach". Pensado para
~2m de radio, apartamento pequeño.

NOTA HONESTA SOBRE VALIDACIÓN:
Este detector NO ha sido validado contra datos reales de tu piso todavía.
No confíes en ningún número de "% de falsos positivos" hasta que hayas
corrido `--mode capture` (ver main.py) durante horas en casa vacía real y
mirado esos datos. Cualquier claim de "0 falsos positivos" basado en RSSI
sintético generado con random.gauss() es circular: los datos se generan con
los mismos parámetros contra los que se comparan.
"""
import time
import math
import statistics
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple


class RSSIMotionDetector:
    """Detector robusto RSSI-only para radio ~2m."""

    def __init__(
        self,
        sample_rate_hz: float = 10.0,
        window_sec: float = 2.0,
        cal_duration_sec: float = 30.0,
        drop_thresh_db: float = 4.0,
        var_factor: float = 2.8,
        std_thresh_db: float = 2.2,
        strong_drop_thresh_db: float = 6.0,
        cooldown_sec: float = 3.0,
        min_motion_duration_sec: float = 0.6,
    ):
        self.sample_rate = sample_rate_hz  # solo orientativo/print; ya no se usa para medir ventanas
        self.window_sec = window_sec
        self.cal_duration = cal_duration_sec
        self.drop_thresh = drop_thresh_db
        self.var_factor = var_factor
        self.std_thresh = std_thresh_db
        self.strong_drop_thresh = strong_drop_thresh_db
        self.cooldown = cooldown_sec
        self.min_motion_dur = min_motion_duration_sec

        self.buf: List[Tuple[float, float]] = []  # (ts, rssi_filtrado), recortado por window_sec real
        self.med_buf: Deque[float] = deque(maxlen=5)
        self.baseline_mean: Optional[float] = None
        self.baseline_var: Optional[float] = None
        self.baseline_std: Optional[float] = None
        self.calibrating = True
        self.cal_data = []
        self.cal_start_time: Optional[float] = None  # se fija en la 1ª muestra real, no asumido

        self.last_event_time = 0.0
        self.motion_start_time: Optional[float] = None
        self.in_motion = False

        # se rellena al terminar la calibración; None mientras tanto
        self.calibration_warning: Optional[str] = None

    def _median_filter(self, rssi: float) -> float:
        self.med_buf.append(rssi)
        return statistics.median(self.med_buf)

    def calibrate_step(self, rssi: float, ts: float) -> bool:
        """Acumula muestras durante cal_duration SEGUNDOS REALES (no muestras).
        wdutil no llega fiable a sample_rate_hz (el subprocess tarda lo que tarda),
        así que medir por nº de muestras alargaba la calibración sin avisar."""
        if self.cal_start_time is None:
            self.cal_start_time = ts
        self.cal_data.append(rssi)
        if (ts - self.cal_start_time) >= self.cal_duration:
            vals = sorted(self.cal_data)
            self.baseline_mean = statistics.mean(vals)
            self.baseline_var = statistics.variance(vals) if len(vals) > 1 else 0.5
            self.baseline_std = math.sqrt(self.baseline_var) if self.baseline_var > 0 else 0.8
            self.baseline_var = max(self.baseline_var, 0.5)
            self.baseline_std = max(self.baseline_std, 0.7)
            self.calibrating = False

            # Chequeo honesto: si el ruido de fondo ya es comparable al
            # threshold de detección, el sistema va a ser inútil (o a disparar
            # solo con el aire acondicionado). Avisamos en vez de callarlo.
            if self.baseline_std * self.var_factor ** 0.5 >= self.drop_thresh:
                self.calibration_warning = (
                    f"Ruido de baseline alto (std={self.baseline_std:.2f}dB) respecto a "
                    f"drop_thresh={self.drop_thresh}dB. Es probable que tengas falsos "
                    f"positivos/negativos. Sube --drop o aleja el ancla de fuentes de "
                    f"interferencia (microondas, otros routers) y vuelve a calibrar."
                )
            print(
                f"\n[CAL] Baseline: mean={self.baseline_mean:.1f} dBm "
                f"var={self.baseline_var:.2f} std={self.baseline_std:.2f} "
                f"({len(vals)} muestras)"
            )
            if self.calibration_warning:
                print(f"[CAL][WARN] {self.calibration_warning}")
            return True
        return False

    def update(self, rssi: float, ts: float = None) -> Tuple[bool, Dict]:
        """Alimenta una muestra RSSI. Retorna (evento_disparado, metrics)."""
        if ts is None:
            ts = time.time()

        rssi_f = self._median_filter(rssi)

        if self.calibrating:
            self.calibrate_step(rssi_f, ts)
            elapsed = (ts - self.cal_start_time) if self.cal_start_time is not None else 0.0
            return False, {
                "calibrating": True,
                "progress": min(1.0, elapsed / self.cal_duration),
                "rssi": rssi_f,
            }

        # Ventana por TIEMPO REAL, no por nº de muestras: si wdutil responde más
        # lento de lo esperado, la ventana sigue cubriendo window_sec segundos
        # reales en vez de "estirarse" y diluir una caída de señal real.
        self.buf.append((ts, rssi_f))
        cutoff = ts - self.window_sec
        while self.buf and self.buf[0][0] < cutoff:
            self.buf.pop(0)

        span = (self.buf[-1][0] - self.buf[0][0]) if len(self.buf) > 1 else 0.0
        if len(self.buf) < 2 or span < self.window_sec * 0.5:
            return False, {"calibrating": False, "rssi": rssi_f, "waiting": True}

        window = [v for (_, v) in self.buf]
        cur_mean = statistics.mean(window)
        cur_var = statistics.variance(window) if len(window) > 1 else 0.0
        cur_std = math.sqrt(cur_var) if cur_var > 0 else 0.0

        drop = self.baseline_mean - cur_mean
        var_ratio = cur_var / self.baseline_var if self.baseline_var else 999.0

        motion_path = drop > self.drop_thresh and var_ratio > self.var_factor
        fluct_path = cur_std > self.std_thresh and drop > 2.0
        presence_path = drop > self.strong_drop_thresh
        is_candidate = motion_path or fluct_path or presence_path

        # Confianza simple y explicable (no pretende ser "bayesiana"):
        # cuánto se pasa cada señal de su propio umbral, acotado a 0-100.
        conf = 0.0
        if self.drop_thresh > 0:
            conf = max(conf, min(100.0, 100.0 * drop / self.drop_thresh) if drop > 0 else 0.0)
        if self.var_factor > 0 and var_ratio > 1:
            conf = max(conf, min(100.0, 100.0 * var_ratio / self.var_factor))
        if not is_candidate:
            conf = min(conf, 20.0)
        conf = round(max(0.0, min(100.0, conf)))

        metrics = {
            "rssi": rssi_f,
            "mean": cur_mean,
            "var": cur_var,
            "std": cur_std,
            "drop": drop,
            "var_ratio": var_ratio,
            "baseline_mean": self.baseline_mean,
            "baseline_std": self.baseline_std,
            "candidate": is_candidate,
            "confidence": conf,
            "reason": (
                "presence_static" if presence_path else
                "motion_fluct" if fluct_path else
                "motion_drop_var" if motion_path else
                "none"
            ),
        }

        now = ts
        if is_candidate:
            if not self.in_motion:
                if self.motion_start_time is None:
                    self.motion_start_time = now
                if (now - self.motion_start_time) >= self.min_motion_dur:
                    if (now - self.last_event_time) > self.cooldown:
                        self.in_motion = True
                        self.last_event_time = now
                        metrics["event"] = "ENTER"
                        return True, metrics
                    metrics["event"] = "CANDIDATE_COOLDOWN"
                else:
                    metrics["event"] = "CANDIDATE_PENDING"
            else:
                self.last_event_time = now  # refresca mientras siga habiendo movimiento
                metrics["event"] = "IN_MOTION"
        else:
            if self.in_motion:
                if (now - self.last_event_time) > 1.0:
                    self.in_motion = False
                    self.motion_start_time = None
                    metrics["event"] = "EXIT"
            else:
                self.motion_start_time = None
                # Adaptación lenta del baseline SOLO si está claramente quieto,
                # para no dejar que un intruso lento "reentrene" el baseline.
                if abs(drop) < 1.0 and cur_std < 1.2:
                    alpha = 0.02
                    self.baseline_mean = (1 - alpha) * self.baseline_mean + alpha * cur_mean
                    self.baseline_var = (1 - alpha) * self.baseline_var + alpha * cur_var
                    self.baseline_std = math.sqrt(self.baseline_var) if self.baseline_var > 0 else self.baseline_std

        return False, metrics