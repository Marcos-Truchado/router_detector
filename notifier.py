"""
notifier.py - Único punto de notificación (webhook + Telegram opcional).

En wifi_m esta misma clase estaba duplicada en dos archivos y ninguna de las
dos copias se llegaba a importar desde main.py (código muerto). Aquí hay una
sola clase, y main.py sí la usa de verdad.
"""
import json
import urllib.request
import urllib.parse
from typing import Dict, Optional


class Notifier:
    def __init__(self, webhook_url: Optional[str] = None,
                 telegram_token: Optional[str] = None,
                 telegram_chat_id: Optional[str] = None):
        self.webhook_url = webhook_url
        self.telegram_token = telegram_token
        self.telegram_chat_id = telegram_chat_id

    def send(self, alert: Dict) -> None:
        msg = (
            f"🚨 INTRUSO DETECTADO\n"
            f"Hora: {alert.get('time_str')}\n"
            f"Confianza: {alert.get('confidence')}%\n"
            f"RSSI: {alert.get('rssi'):.1f} dBm (caída {alert.get('drop'):.1f} dB)\n"
            f"Motivo: {alert.get('reason')}"
        )
        print(f"[NOTIFIER] {msg}")

        if self.webhook_url:
            self._post_webhook(msg, alert)
        if self.telegram_token and self.telegram_chat_id:
            self._post_telegram(msg)

    def _post_webhook(self, msg: str, alert: Dict) -> None:
        try:
            data = json.dumps({"text": msg, "alert": alert}).encode()
            req = urllib.request.Request(
                self.webhook_url, data=data, headers={"Content-Type": "application/json"}
            )
            urllib.request.urlopen(req, timeout=3)
        except Exception as e:
            print(f"[NOTIFIER][WARN] webhook falló: {e}")

    def _post_telegram(self, msg: str) -> None:
        try:
            url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            data = urllib.parse.urlencode({"chat_id": self.telegram_chat_id, "text": msg}).encode()
            urllib.request.urlopen(url, data=data, timeout=5)
        except Exception as e:
            print(f"[NOTIFIER][WARN] telegram falló: {e}")
