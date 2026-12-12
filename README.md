# Vigía de vacantes UADE (packs)

Servicio que corre 24/7 en Render. Inicia sesión en inscripciones.uade.edu.ar con tu cuenta UADE (Microsoft),
busca los packs del turno noche cada ~2 minutos y **te manda un mail** cuando:

- un pack vigilado pasa de 0 a tener vacantes (🚨),
- aparece un pack nuevo en los años vigilados (🆕),
- no puede iniciar sesión o falla varias veces seguidas (⚠️), y cuando se recupera (✅),
- arranca (👀) y una vez por día para confirmar que sigue vivo (💤).

Se vigila **por año académico**, no por código de pack: cualquier pack de 4to o 5to año
(incluso uno que agreguen más adelante) entra solo.

## 1. Contraseña de aplicación de Gmail (para mandar el mail)

1. Tu cuenta de Google tiene que tener la verificación en dos pasos activada.
2. Entrá a https://myaccount.google.com/apppasswords, creá una con el nombre "vigia-uade" y copiá los 16 caracteres.
3. Eso va en `SMTP_PASS`, y tu Gmail en `SMTP_USER`. `MAIL_TO` es a dónde querés recibir los avisos (puede ser el mismo Gmail).

> Si preferís otro proveedor, cambiá `SMTP_HOST` / `SMTP_PORT` (465 = SSL, 587 = STARTTLS).

## 2. Subir el código a GitHub

Creá un repositorio **privado** en GitHub y subí estos archivos (`vigia.py`, `Dockerfile`, `requirements.txt`, `render.yaml`, `.gitignore`, `README.md`).
No pongas contraseñas en ningún archivo: van en Render.

## 3. Crear el servicio en Render

Opción A, con Blueprint: en Render → **New → Blueprint** → elegí el repo. Lee `render.yaml` y te pide los secretos.

Opción B, a mano: **New → Background Worker** → elegí el repo → Runtime **Docker** → plan Starter (512 MB alcanza).

Variables de entorno (Environment):

| Variable | Valor |
|---|---|
| `UADE_EMAIL` | tu mail UADE completo (ej. `usuario@uade.edu.ar`) |
| `UADE_PASSWORD` | tu contraseña UADE |
| `MAIL_TO` | mail donde recibir avisos |
| `SMTP_USER` | tu Gmail |
| `SMTP_PASS` | la contraseña de aplicación de 16 caracteres |
| `TURNO` | `10154` (NOCHE) |
| `VIGILAR_ANIOS` | `CUARTO AÑO,QUINTO AÑO` |
| `INTERVALO_SEG` | `120` |

Opcionales: `VIGILAR_PACKS` (ej. `4N1621A` o `1865`), `ANIO_ACADEMICO`, `JITTER_SEG`, `HEARTBEAT_HORAS` (0 = sin mail diario),
`NTFY_TOPIC` (push al celular con la app ntfy), `PACK_URL` (si el botón del pack no aparece).

Códigos de turno: 10152 MAÑANA · 10153 TARDE · 10154 NOCHE · 10155 INTENSIVO · 10156 ONLINE.

## 4. Comprobar que anda

En la pestaña **Logs** del servicio tenés que ver algo así:

```
Vigía iniciado. Turno=10154 ...
Iniciando sesión en Microsoft…
Login OK.
Página del pack abierta.
Vigilados: 4N1621A=0, 5N1621A=0
Próxima búsqueda en 137 s.
```

y te tiene que llegar el mail **"👀 Vigía UADE iniciado"** con la lista de packs.

Si dice `ERROR de login`, revisá `UADE_EMAIL` (mail completo) y `UADE_PASSWORD`. Ante errores de login el vigía
espera 1 hora antes de reintentar, para no bloquear tu cuenta.

## Probar en tu compu (opcional)

```bash
pip install playwright==1.57.0 && playwright install chromium
export UADE_EMAIL=... UADE_PASSWORD=... HEADLESS=0   # HEADLESS=0 muestra el navegador
python vigia.py
```

## Notas

- Si cambiás la contraseña de UADE, actualizala en Render (Environment) y el servicio se reinicia solo.
- Cuando te llegue el aviso, anotate rápido desde la web: el vigía sólo mira, nunca agrega nada al carrito.
- Si Microsoft empieza a pedir verificación en dos pasos, el vigía te avisa por mail y no puede seguir solo.
