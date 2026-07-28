"""
detector.py - Core de detección de movimiento por RSSI
Basado en WiRSSI (RSSI-only passive human tracking) [1] y observaciones de que
las fluctuaciones RSSI representan presencia/movimiento humano [2].

[1] WiRSSI bistatic WiFi sensing framework that enables RSSI-only passive human tracking
[2] RSSI fluctuations can represent human presence and movement

Diseñado para 2m radio, apartamento pequeño, sin mascotas.
"""
import time
import math
from collections import deque
import statistics
from typing import Deque, Dict, Optional, Tuple

class RSSIMotionDetector:
    """
    Detector robusto para 2m.
    Usa: caída de media + subida de varianza/std + skewness izquierda
    """
    def __init__(
        self,
        sample_rate_hz: float = 10.0,
        window_sec: float = 2.0,
        cal_duration_sec: float = 30.0,
        drop_thresh_db: float = 4.0,       # caida minima respecto baseline para 2m
        var_factor: float = 2.8,           # var_actual > var_base * factor
        std_thresh_db: float = 2.2,        # std minima en ventana con movimiento
        strong_drop_thresh_db: float = 6.0,  # caida que cuenta SOLA, sin exigir varianza (bloqueo estatico de LOS)
        cooldown_sec: float = 3.0,
        min_motion_duration_sec: float = 0.6
    ):
        self.sample_rate = sample_rate_hz
        self.window_size = int(window_sec * sample_rate_hz)
        self.cal_duration = cal_duration_sec
        self.drop_thresh = drop_thresh_db
        self.var_factor = var_factor
        self.std_thresh = std_thresh_db
        self.strong_drop_thresh = strong_drop_thresh_db
        self.cooldown = cooldown_sec
        self.min_motion_dur = min_motion_duration_sec

        self.buf: Deque[float] = deque(maxlen=self.window_size)
        self.med_buf: Deque[float] = deque(maxlen=5)  # median filter
        self.baseline_mean: Optional[float] = None
        self.baseline_var: Optional[float] = None
        self.baseline_std: Optional[float] = None
        self.calibrating = True
        self.cal_data = []

        self.last_event_time = 0
        self.motion_start_time: Optional[float] = None
        self.in_motion = False

    def _median_filter(self, rssi: float) -> float:
        self.med_buf.append(rssi)
        return statistics.median(self.med_buf)

    def calibrate_step(self, rssi: float) -> bool:
        """Acumula durante cal_duration. Retorna True cuando termina."""
        self.cal_data.append(rssi)
        if len(self.cal_data) >= self.cal_duration * self.sample_rate:
            # quitar outliers con IQR
            vals = sorted(self.cal_data)
            # usar media robusta
            self.baseline_mean = statistics.mean(vals)
            self.baseline_var = statistics.variance(vals) if len(vals) > 1 else 0.5
            self.baseline_std = math.sqrt(self.baseline_var) if self.baseline_var > 0 else 0.8
            # asegurar minimos razonables
            self.baseline_var = max(self.baseline_var, 0.5)
            self.baseline_std = max(self.baseline_std, 0.7)
            self.calibrating = False
            print(f"[CAL] Baseline: mean={self.baseline_mean:.1f} dBm var={self.baseline_var:.2f} std={self.baseline_std:.2f} con {len(vals)} muestras")
            return True
        return False

    def update(self, rssi: float, ts: float = None) -> Tuple[bool, Dict]:
        """
        Alimenta una nueva muestra RSSI.
        Retorna (motion_event_triggered, metrics)
        motion_event_triggered solo es True en el borde de entrada.
        """
        if ts is None:
            ts = time.time()

        rssi_f = self._median_filter(rssi)

        if self.calibrating:
            done = self.calibrate_step(rssi_f)
            return False, {"calibrating": True, "progress": len(self.cal_data) / (self.cal_duration*self.sample_rate), "rssi": rssi_f}

        self.buf.append(rssi_f)
        if len(self.buf) < self.window_size // 2:
            return False, {"calibrating": False, "rssi": rssi_f, "waiting": True}

        window = list(self.buf)
        cur_mean = statistics.mean(window)
        cur_var = statistics.variance(window) if len(window) > 1 else 0
        cur_std = math.sqrt(cur_var) if cur_var>0 else 0
        cur_min = min(window)
        cur_max = max(window)

        # métricas clave para 2m: caída + varianza
        drop = self.baseline_mean - cur_mean  # positivo si cae
        var_ratio = cur_var / self.baseline_var if self.baseline_var else 999

        # skewness simplificada: (mean - median) / std ; negativa = cola izquierda (típico humano)
        cur_median = statistics.median(window)
        skew_proxy = (cur_mean - cur_median) / (cur_std + 0.1)

        is_candidate = (
            (drop > self.drop_thresh and var_ratio > self.var_factor)  # MOTION: caida + fluctuacion
            or (cur_std > self.std_thresh and drop > 2.0)               # MOTION: fluctuacion fuerte
            or (drop > self.strong_drop_thresh)                          # PRESENCE: bloqueo estatico, caida sola basta
        )

        metrics = {
            "rssi": rssi_f,
            "mean": cur_mean,
            "var": cur_var,
            "std": cur_std,
            "drop": drop,
            "var_ratio": var_ratio,
            "min": cur_min,
            "max": cur_max,
            "skew": skew_proxy,
            "baseline_mean": self.baseline_mean,
            "baseline_var": self.baseline_var,
            "candidate": is_candidate
        }

        # máquina de estados con hysteresis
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
                    else:
                        metrics["event"] = "CANDIDATE_COOLDOWN"
                else:
                    metrics["event"] = "CANDIDATE_PENDING"
            else:
                metrics["event"] = "IN_MOTION"
        else:
            # si no es candidato, salir de movimiento
            if self.in_motion:
                # dejar margen
                if (now - self.last_event_time) > 1.0:
                    self.in_motion = False
                    self.motion_start_time = None
                    metrics["event"] = "EXIT"
            else:
                self.motion_start_time = None
                # actualización lenta del baseline cuando está quieto (adaptive)
                if abs(drop) < 1.0 and cur_std < 1.2:
                    # EMA
                    alpha = 0.02
                    self.baseline_mean = (1-alpha)*self.baseline_mean + alpha*cur_mean
                    self.baseline_var = (1-alpha)*self.baseline_var + alpha*cur_var

        return False, metrics
