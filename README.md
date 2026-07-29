# RSSI Presence Detector — ZTE F6600P

Fusión de los tres prototipos previos (wifi_g / wifi_k / wifi_m), quedándonos
solo con lo que está probado que funciona y quitando lo que no.

## Qué necesitas

Solo tu portátil (o más adelante una Raspberry Pi) conectado por WiFi al
router. **No se toca el router para nada** — ni telnet, ni exploits, ni
`factory_mode_auth`. El ZTE F6600P puede ser 100% de fábrica; el sistema lee
el RSSI que tu propio equipo mide de su conexión, no algo que el router
"reporte". Por eso funciona sin saber siquiera si tu firmware expone algo.

## Cambios respecto a los tres prototipos anteriores

- **Detector**: base de `wifi_k` (el más consistente), + aviso automático en
  calibración si el ruido de fondo es demasiado alto para los thresholds
  elegidos, + métrica de confianza explicable.
- **anchor_mode**: lectura de RSSI en macOS vía `wdutil`, con fallback lento
  real (a diferencia de `wifi_g`, cuyo README prometía ese fallback pero el
  código no lo tenía).
- **Persistencia real**: SQLite en vez de prints sueltos o un CSV a medias.
- **Webhook real**: implementado y usado desde `main.py` (en `wifi_g`/`wifi_k`
  el README lo prometía y no existía en el código).
- **`notifier.py` único**: en `wifi_m` la misma clase estaba duplicada en dos
  archivos y ninguno de los dos se importaba desde `main.py`. Aquí hay una
  sola clase y sí se usa.
- **Se eliminó**: telnet/exploit al router, dashboard web, "fusión bayesiana"
  de 6 capas y el modo híbrido multi-sensor de `wifi_m`. Ninguna de esas
  piezas estaba validada con datos reales ni conectada de verdad al resto del
  sistema — es mejor no arrastrar esa complejidad a un MVP que aún no sabemos
  si detecta bien en tu piso concreto.
- **Se eliminaron los tests sintéticos tipo `simulator.py`**: generaban
  "intrusos" con `random.gauss()` ajustado a los propios thresholds del
  detector, lo cual demuestra que el código no crashea, no que el sistema
  detecte intrusos reales. En su lugar hay un modo `capture`.

## Paso 1 — Instalar el sudoers rule (macOS)

```bash
sudo visudo
# añade al final, sustituyendo tu usuario:
tu_usuario ALL=(root) NOPASSWD: /usr/bin/wdutil info
```

## Paso 2 — Capturar datos reales (obligatorio antes de fiarte de nada)

```bash
# Casa vacía, quieta, 5 minutos:
python3 main.py --mode capture --seconds 300 --label casa_vacia

# Tú cruzando delante del ancla varias veces, 2 minutos:
python3 main.py --mode capture --seconds 120 --label cruzando
```

Esto llena `intrusion_events.db` (tabla `raw_capture`) con RSSI real y
timestamps. Revísalo con cualquier cliente SQLite antes de confiar en los
thresholds por defecto — están heredados de los prototipos anteriores, no
calibrados para tu piso.

## Paso 3 — Detección en tiempo real

```bash
python3 main.py --mode detect --calibrate 30 --verbose
```

Con notificación:

```bash
python3 main.py --mode detect --calibrate 30 --webhook https://tu-servidor.com/alerta
# o Telegram:
python3 main.py --mode detect --calibrate 30 --telegram-token TU_TOKEN --telegram-chat-id TU_CHAT_ID
```

Todo evento se guarda también en `intrusion_events.db` (tabla `events`).

## Ajuste de thresholds

```
--drop            caída mínima en dB para el path movimiento+varianza
--strong-drop     caída que cuenta sola como presencia estática
--var-factor      cuántas veces la varianza base cuenta como "spike"
--std             std mínima para el path de fluctuación
--cooldown        segundos entre detecciones
```

Si al calibrar ves `[CAL][WARN] Ruido de baseline alto...`, tu entorno tiene
demasiada interferencia para los thresholds actuales — sube `--drop` o
reubica el ancla lejos de microondas / otros routers.

## Limitaciones honestas (siguen aplicando)

- Un solo punto de cobertura (~2m alrededor del ancla). No cubre toda la casa.
- RSSI, no CSI: más basto que lo que usan los papers académicos.
- No discrimina persona/mascota/objeto — es disrupción de RF, no "humano".
- No validado contra intrusión real, solo contra ti caminando delante.
- Los thresholds por defecto son un punto de partida, no un número mágico.

## Siguiente paso razonable

Con esto corriendo y datos de `capture` reales, el siguiente nodo lógico —
cuando tenga sentido, no antes — es un segundo ancla barata (móvil viejo,
Raspberry Pi) en otra zona de la casa, combinando ambas señales con lógica OR
simple. Eso sí es avanzar hacia "ubicuo" sin inventar una arquitectura de
fusión de 6 capas que no se ha probado.
