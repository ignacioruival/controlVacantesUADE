# Vigía de vacantes UADE (packs)

Corre gratis en **GitHub Actions** cada ~10 minutos. Inicia sesión en inscripciones.uade.edu.ar con tu cuenta UADE
(Microsoft), busca los packs del turno configurado y **te manda un mail** cuando:

- un pack vigilado pasa de 0 a tener vacantes (🚨),
- aparece un pack nuevo en los años vigilados (🆕),
- no puede iniciar sesión o falla 3 veces seguidas (⚠️), y cuando se recupera (✅),
- arranca por primera vez (👀) y una vez por día para confirmar que sigue vivo (💤).

Se vigila **por año académico**, no por código de pack: cualquier pack de esos años (incluso uno nuevo) entra solo.

## Seguridad

- Las contraseñas van como **Secrets** del repositorio: están cifradas, no aparecen en el código ni en los logs
  (GitHub las tapa con `***`) y no se pueden leer desde afuera aunque el repo sea público.
- Entre ejecuciones se guarda la sesión de Microsoft **cifrada con una clave derivada de tu contraseña**, para no
  iniciar sesión con contraseña cada 10 minutos.
- El workflow sólo corre por horario o a mano (no por pull requests de terceros).

## Configuración (Settings → Secrets and variables → Actions)

**Secrets** (pestaña *Secrets*):

| Nombre | Valor |
|---|---|
| `UADE_EMAIL` | tu mail UADE completo |
| `UADE_PASSWORD` | tu contraseña UADE |
| `MAIL_TO` | mail donde recibir avisos |
| `SMTP_USER` | Gmail desde el que se envían |
| `SMTP_PASS` | contraseña de aplicación de Gmail (16 letras, sin espacios) |

**Variables** (pestaña *Variables*, opcionales; si no están se usan estos valores):
`TURNO` = `10154` (NOCHE) · `VIGILAR_ANIOS` = `CUARTO AÑO,QUINTO AÑO` · `VIGILAR_PACKS` (ej. `4N1621A`) ·
`HEARTBEAT_HORAS` = `24` (0 = sin mail diario) · `ANIO_ACADEMICO` = `-1`.

Códigos de turno: 10152 MAÑANA · 10153 TARDE · 10154 NOCHE · 10155 INTENSIVO · 10156 ONLINE.

## Probar / ver qué pasa

Pestaña **Actions** → "Vigía de vacantes UADE" → **Run workflow** para correrlo ya. En el log del paso
"Revisar vacantes" tenés que ver `Login OK` y `Vigilados: 4N1621A=0, 5N1621A=0`, y te llega el mail "👀 Vigía UADE iniciado".

## Para apagarlo

Actions → "Vigía de vacantes UADE" → menú `···` → **Disable workflow**.

## Notas

- GitHub pausa los workflows programados de repos públicos tras 60 días sin actividad en el repo; si pasa,
  te avisa por mail y se reactiva desde la pestaña Actions.
- El vigía sólo mira: anotarte lo hacés vos desde la web.
- También puede correr como proceso permanente (`MODO=loop`, por ejemplo con el `Dockerfile` en un servidor).
