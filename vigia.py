"""
Vigía de vacantes UADE (packs).

Corre como proceso permanente (Render Background Worker):
  1. Inicia sesión en inscripciones.uade.edu.ar con tu cuenta Microsoft UADE.
  2. Abre la página del pack (InscripcionPackBuscar.aspx).
  3. Cada INTERVALO_SEG busca el turno configurado y lee la tabla de packs.
  4. Te manda un mail cuando un pack vigilado pasa a tener vacantes,
     cuando aparece un pack nuevo, o cuando algo falla (sesión, login).

Toda la configuración va por variables de entorno (ver README.md).
"""

import asyncio
import base64
import hashlib
import json
import os
import random
import smtplib
import ssl
import sys
import time
import traceback
import urllib.request
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

from playwright.async_api import async_playwright, TimeoutError as PWTimeout

# ----------------------------- Configuración -----------------------------

BASE = os.environ.get("UADE_BASE", "https://inscripciones.uade.edu.ar").rstrip("/")
UADE_EMAIL = os.environ.get("UADE_EMAIL", "")
UADE_PASSWORD = os.environ.get("UADE_PASSWORD", "")

# URL directa de la página del pack (opcional). Si no se da, se toma del botón
# "¡INSCRIBIRME AL PACK!" de inscripciones.uade.edu.ar (recomendado: cambia cada año).
PACK_URL = os.environ.get("PACK_URL", "")

TURNO = os.environ.get("TURNO", "10154")  # 10152 MAÑANA · 10153 TARDE · 10154 NOCHE · 10155 INTENSIVO · 10156 ONLINE
ANIO_ACADEMICO = os.environ.get("ANIO_ACADEMICO", "-1")  # -1 = todos
# Se vigila por AÑO (cualquier pack de esos años, incluidos los nuevos). Vacío = todos los del turno.
VIGILAR_ANIOS = [a.strip().upper() for a in os.environ.get("VIGILAR_ANIOS", "CUARTO AÑO,QUINTO AÑO").split(",") if a.strip()]
# Opcional: packs puntuales por código (4N1621A) o número (1865).
VIGILAR_PACKS = [a.strip().upper() for a in os.environ.get("VIGILAR_PACKS", "").split(",") if a.strip()]

INTERVALO_SEG = int(os.environ.get("INTERVALO_SEG", "120"))
JITTER_SEG = int(os.environ.get("JITTER_SEG", "30"))
HEARTBEAT_HORAS = float(os.environ.get("HEARTBEAT_HORAS", "24"))  # mail "sigo vivo"; 0 = desactivado
FALLOS_PARA_AVISAR = int(os.environ.get("FALLOS_PARA_AVISAR", "3"))

MAIL_TO = os.environ.get("MAIL_TO", "")
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")  # opcional: push al celular con la app ntfy

HEADLESS = os.environ.get("HEADLESS", "1") != "0"
DEBUG_DIR = os.environ.get("DEBUG_DIR", "/tmp/vigia-debug")

AR = timezone(timedelta(hours=-3))

SEL_TURNO = "#ContentPlaceHolder1_cboTurno"
SEL_ANIO = "#ContentPlaceHolder1_cboAnioAcademico"
SEL_BUSCAR = "#ContentPlaceHolder1_btnBuscar"
GRILLA_ID = "ContentPlaceHolder1_grdPacks_grdResultados"


def log(*a):
    print(datetime.now(AR).strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


class ErrorLogin(Exception):
    """Credenciales rechazadas o verificación en dos pasos: no conviene reintentar seguido."""


class ErrorSesion(Exception):
    """La página del pack no está disponible (sesión vencida, 401, caída)."""


# ------------------------------- Avisos ----------------------------------

def enviar_mail(asunto, cuerpo):
    if not (MAIL_TO and SMTP_USER and SMTP_PASS):
        log("[mail desactivado]", asunto, "|", cuerpo.replace("\n", " / "))
        return
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = SMTP_USER
    msg["To"] = MAIL_TO
    msg.set_content(cuerpo + "\n\n— Vigía de vacantes UADE (" + datetime.now(AR).strftime("%d/%m %H:%M") + ")")
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
                s.login(SMTP_USER, SMTP_PASS)
                s.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(SMTP_USER, SMTP_PASS)
                s.send_message(msg)
        log("Mail enviado:", asunto)
    except Exception as e:
        log("ERROR enviando mail:", repr(e))


def enviar_ntfy(asunto, cuerpo, urgente):
    if not NTFY_TOPIC:
        return
    try:
        req = urllib.request.Request(
            "https://ntfy.sh/" + NTFY_TOPIC,
            data=cuerpo.encode("utf-8"),
            headers={"Title": asunto.encode("ascii", "ignore").decode(),
                     "Priority": "urgent" if urgente else "default",
                     "Tags": "rotating_light" if urgente else "information_source"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        log("ERROR enviando ntfy:", repr(e))


def avisar(asunto, cuerpo, urgente=False):
    enviar_mail(asunto, cuerpo)
    enviar_ntfy(asunto, cuerpo, urgente)


# ------------------------------ Lógica pura ------------------------------

def es_vigilado(p):
    if not VIGILAR_ANIOS and not VIGILAR_PACKS:
        return True
    return (p["anio"].upper() in VIGILAR_ANIOS
            or p["desc"].upper() in VIGILAR_PACKS
            or p["pack"].upper() in VIGILAR_PACKS)


def describir(p):
    return f"Pack {p['pack']} · {p['desc']} · {p['anio']} · {p['sede']} → {p['vacantes']} vacante(s)"


class Estado:
    """Recuerda lo visto para avisar sólo de cambios (no en cada búsqueda)."""

    def __init__(self):
        self.vacantes = {}       # pack -> vacantes de la búsqueda anterior
        self.conocidos = None    # packs vistos; None hasta la primera búsqueda

    def procesar(self, packs):
        vig = [p for p in packs if es_vigilado(p)]
        primera = self.conocidos is None
        nuevos = [] if primera else [p for p in vig if p["pack"] not in self.conocidos]
        # Pasó de 0 (o de no existir) a tener vacantes. En la primera búsqueda también avisa
        # si un pack vigilado ya arranca con vacantes.
        liberados = [p for p in vig if p["vacantes"] > 0 and self.vacantes.get(p["pack"], 0) == 0]
        self.conocidos = (self.conocidos or set()) | {p["pack"] for p in vig}
        self.vacantes = {p["pack"]: p["vacantes"] for p in vig}
        return vig, liberados, nuevos, primera


# ------------------------------ Navegador --------------------------------

JS_LEER_GRILLA = """
(id) => {
  const t = document.getElementById(id);
  if (!t) return null;
  const filas = [...t.rows];
  const head = [...filas[0].cells].map(c => c.innerText.trim().toUpperCase());
  const col = n => head.indexOf(n);
  const iP = col('PACK'), iD = col('DESCRIPCIÓN'), iA = col('AÑO ACADÉMICO'),
        iS = col('SEDE'), iV = col('VACANTES');
  if (iP < 0 || iV < 0) return null;
  return filas.slice(1).filter(r => r.cells.length > iV).map(r => ({
    pack: r.cells[iP].innerText.trim(),
    desc: iD >= 0 ? r.cells[iD].innerText.trim() : '',
    anio: iA >= 0 ? r.cells[iA].innerText.trim() : '',
    sede: iS >= 0 ? r.cells[iS].innerText.trim() : '',
    vacantes: parseInt(r.cells[iV].innerText.trim(), 10) || 0
  }));
}
"""


async def guardar_debug(page, nombre):
    try:
        os.makedirs(DEBUG_DIR, exist_ok=True)
        await page.screenshot(path=os.path.join(DEBUG_DIR, nombre + ".png"))
    except Exception:
        pass


async def login_microsoft(page):
    """Completa el login de Microsoft (o ADFS de UADE) con usuario y contraseña."""
    if not (UADE_EMAIL and UADE_PASSWORD):
        raise ErrorLogin("Faltan UADE_EMAIL / UADE_PASSWORD en las variables de entorno.")
    log("Iniciando sesión en Microsoft…", page.url.split("?")[0])

    # Con una sesión de Microsoft guardada puede volver solo a UADE, o mostrar "Elegí una cuenta".
    email = page.locator('input[name="loginfmt"]:visible, input[type="email"]:visible').first
    tiles = page.locator("#tilesHolder .table[role='button'], #tilesHolder [data-test-id]")
    limite = time.time() + 40
    while time.time() < limite:
        if page.url.startswith(BASE):
            log("Sesión de Microsoft reutilizada, sin contraseña.")
            return
        if await email.count():
            break
        if await tiles.count():
            propia = tiles.filter(has_text=UADE_EMAIL)
            if await propia.count():
                await propia.first.click()
                log("Cuenta elegida en 'Elegí una cuenta'.")
            else:
                await page.locator("#otherTile, #otherTileText").first.click()
            await page.wait_for_timeout(2000)
            continue
        await page.wait_for_timeout(800)
    if page.url.startswith(BASE):
        return
    if await email.count():
        await email.fill(UADE_EMAIL)
        await page.locator('#idSIButton9, input[type="submit"]').first.click()
    elif not await page.locator('input[type="password"]:visible').count():
        await guardar_debug(page, "login-sin-email")
        raise ErrorLogin("No apareció el campo de mail de Microsoft (url: " + page.url.split("?")[0] + ").")

    # Contraseña: Microsoft (passwd) o ADFS federado (passwordInput)
    pwd = page.locator('input[name="passwd"]:visible, #passwordInput:visible, input[type="password"]:visible').first
    limite = time.time() + 40
    while time.time() < limite and not await pwd.count():
        if page.url.startswith(BASE):
            log("Microsoft no pidió contraseña (sesión recordada).")
            return
        if await page.locator("#usernameError").count():
            break
        await page.wait_for_timeout(800)
    if not await pwd.count():
        await guardar_debug(page, "login-sin-password")
        err = await page.locator("#usernameError").all_inner_texts()
        raise ErrorLogin("No apareció el campo de contraseña. " + " ".join(err))
    await pwd.fill(UADE_PASSWORD)
    await page.locator('#idSIButton9:visible, #submitButton:visible, input[type="submit"]:visible').first.click()

    # Después de la contraseña: error, MFA, "¿Mantener la sesión?" o vuelta a UADE.
    limite = time.time() + 60
    while time.time() < limite:
        await page.wait_for_timeout(1500)
        url = page.url
        if url.startswith(BASE):
            log("Login OK.")
            return
        if await page.locator("#passwordError, #errorText:visible, #error:visible").count():
            await guardar_debug(page, "login-error")
            raise ErrorLogin("Microsoft rechazó el usuario o la contraseña.")
        if await page.locator('#idDiv_SAOTCS_Proofs, #idDiv_SAOTCC_Title, input[name="otc"], #idDiv_SAASDS_Title').count():
            await guardar_debug(page, "login-mfa")
            raise ErrorLogin("Microsoft pide verificación en dos pasos; el vigía no puede completarla.")
        if await page.locator("#KmsiCheckboxField, #KmsiDescription").count() or "kmsi" in url.lower():
            await page.locator("#idSIButton9").click()  # "Sí, mantener la sesión iniciada"
            continue
    await guardar_debug(page, "login-timeout")
    raise ErrorLogin("El login no volvió a inscripciones.uade.edu.ar en 60 s (url: " + page.url.split("?")[0] + ").")


async def abrir_pagina_pack(context):
    """Inicia sesión si hace falta y devuelve la pestaña de InscripcionPackBuscar lista para buscar."""
    page = await context.new_page()
    await page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)

    logueado = await page.locator('a[href*="/Account/SignOut"]').count() > 0
    if not logueado:
        await page.goto(BASE + "/Account/SignIn", wait_until="domcontentloaded", timeout=60000)
        if not page.url.startswith(BASE):
            await login_microsoft(page)
        await page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
        if not await page.locator('a[href*="/Account/SignOut"]').count():
            await guardar_debug(page, "post-login")
            raise ErrorSesion("Después del login no aparece la sesión en inscripciones.uade.edu.ar.")

    link = page.locator('a.link-inscripciones[data-linkid*="InscripcionPackBuscar"]').first
    # Los botones de inscripción se cargan por AJAX unos segundos después de abrir la página.
    try:
        await link.wait_for(state="attached", timeout=45000)
    except PWTimeout:
        pass
    url_pack = PACK_URL
    pack_page = None
    if await link.count():
        url_pack = url_pack or await link.get_attribute("data-linkid")
        # Usar el botón real, por si la web prepara la sesión del sistema de packs al hacer clic.
        try:
            async with context.expect_page(timeout=20000) as info:
                await link.evaluate("el => (window.jQuery ? jQuery(el).trigger('click') : el.click())")
            pack_page = await info.value
            await pack_page.wait_for_load_state("domcontentloaded", timeout=60000)
        except PWTimeout:
            pack_page = None
    if pack_page is None or not await pack_page.locator(SEL_BUSCAR).count():
        if not url_pack:
            await guardar_debug(page, "sin-link-pack")
            raise ErrorSesion("No encontré el botón '¡INSCRIBIRME AL PACK!' (¿cerró la inscripción?) y no hay PACK_URL.")
        if pack_page is None:
            pack_page = await context.new_page()
        await pack_page.goto(url_pack, wait_until="domcontentloaded", timeout=60000)

    if not await pack_page.locator(SEL_BUSCAR).count():
        await guardar_debug(pack_page, "pack-sin-formulario")
        raise ErrorSesion("La página del pack no muestra el formulario (título: " + (await pack_page.title()) + ").")

    await page.close()
    log("Página del pack abierta.")
    return pack_page


async def buscar(pack_page):
    """Elige turno/año, aprieta Buscar (postback asíncrono) y devuelve la lista de packs."""
    if not await pack_page.locator(SEL_BUSCAR).count():
        raise ErrorSesion("Desapareció el formulario de búsqueda (sesión vencida).")
    await pack_page.select_option(SEL_TURNO, TURNO)
    if await pack_page.locator(SEL_ANIO).count():
        await pack_page.select_option(SEL_ANIO, ANIO_ACADEMICO)
    await pack_page.evaluate(f"() => {{ const g = document.getElementById('{GRILLA_ID}'); if (g) g.dataset.vieja = '1'; }}")
    await pack_page.click(SEL_BUSCAR)
    try:
        # Termina cuando aparece la tabla nueva, o cuando la página perdió el formulario
        # (sesión vencida / error del servidor), para no quedarse esperando.
        await pack_page.wait_for_function(
            f"() => {{ const g = document.getElementById('{GRILLA_ID}');"
            f" return (g && !g.dataset.vieja) || !document.querySelector('{SEL_BUSCAR}'); }}",
            timeout=40000,
        )
    except PWTimeout:
        raise ErrorSesion("La búsqueda no devolvió la tabla de packs en 40 s.")
    except Exception as e:  # la página navegó (p. ej. a un 401) mientras esperábamos
        if "navigat" not in str(e).lower() and "destroyed" not in str(e).lower():
            raise
        await pack_page.wait_for_load_state("domcontentloaded")
    if not await pack_page.locator(SEL_BUSCAR).count():
        raise ErrorSesion("Después de Buscar la página perdió el formulario (sesión vencida).")
    packs = await pack_page.evaluate(JS_LEER_GRILLA, GRILLA_ID)
    if packs is None:
        raise ErrorSesion("No pude leer la tabla de packs (¿cambió el formato?).")
    return packs


# --------------------- Estado persistente y sesión cifrada ----------------
# En GitHub Actions cada ejecución empieza de cero: lo que hay que recordar entre
# ejecuciones se guarda en STATE_DIR (el workflow lo conserva con actions/cache).

STATE_DIR = os.environ.get("STATE_DIR", "")
MODO = os.environ.get("MODO", "loop")  # "loop" = proceso permanente · "once" = una revisión y termina


def _ruta(nombre):
    return os.path.join(STATE_DIR, nombre) if STATE_DIR else None


def cargar_estado():
    r = _ruta("estado.json")
    if r and os.path.exists(r):
        try:
            with open(r, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log("No pude leer el estado guardado:", repr(e))
    return {}


def guardar_estado(st):
    r = _ruta("estado.json")
    if not r:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(r, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)


def _fernet():
    # Clave derivada de tu contraseña: sólo quien tiene el secret puede descifrar la sesión.
    from cryptography.fernet import Fernet
    clave = hashlib.sha256(b"uade-vigia-sesion:" + UADE_PASSWORD.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(clave))


def cargar_sesion():
    r = _ruta("sesion.bin")
    if not (r and os.path.exists(r) and UADE_PASSWORD):
        return None
    try:
        with open(r, "rb") as f:
            return json.loads(_fernet().decrypt(f.read()))
    except Exception:
        log("La sesión guardada no sirve (¿cambió la contraseña?); se inicia sesión de nuevo.")
        return None


def guardar_sesion(storage):
    r = _ruta("sesion.bin")
    if not (r and UADE_PASSWORD):
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(r, "wb") as f:
        f.write(_fernet().encrypt(json.dumps(storage).encode()))


# ------------------------- Reacción a cada resultado ----------------------

def estado_desde(st):
    e = Estado()
    e.vacantes = st.get("vacantes", {})
    e.conocidos = set(st["conocidos"]) if st.get("conocidos") is not None else None
    return e


def volcar_estado(st, e):
    st["vacantes"] = e.vacantes
    st["conocidos"] = sorted(e.conocidos) if e.conocidos is not None else None


def procesar_exito(st, estado, packs):
    vig, liberados, nuevos, _ = estado.procesar(packs)
    volcar_estado(st, estado)
    log("Vigilados:", ", ".join(f"{p['desc']}={p['vacantes']}" for p in vig) or "(ninguno)")

    if st.get("avisado_falla"):
        avisar("✅ Vigía UADE funcionando de nuevo", "La búsqueda volvió a funcionar.\n\n" +
               "\n".join(describir(p) for p in vig))
    st["fallos"], st["avisado_falla"] = 0, False
    st.pop("login_bloqueado_hasta", None)

    if not st.get("arranque_avisado"):
        st["arranque_avisado"] = True
        st["ultimo_heartbeat"] = time.time()
        avisar("👀 Vigía UADE iniciado",
               "Ya estoy vigilando estos packs (te aviso cuando alguno tenga vacantes o aparezca uno nuevo):\n\n" +
               ("\n".join(describir(p) for p in vig) or "(ninguno coincide con VIGILAR_ANIOS / VIGILAR_PACKS)"))

    if liberados:
        avisar("🚨 ¡HAY VACANTE en UADE! " + ", ".join(p["desc"] for p in liberados),
               "Se liberaron vacantes:\n\n" +
               "\n".join(("[NUEVO] " if p in nuevos else "") + describir(p) for p in liberados) +
               "\n\nAnotate desde https://inscripciones.uade.edu.ar/ → Inscribite → ¡INSCRIBIRME AL PACK!",
               urgente=True)
    nuevos_sin_vacante = [p for p in nuevos if p not in liberados]
    if nuevos_sin_vacante:
        avisar("🆕 Nuevo pack en UADE: " + ", ".join(p["desc"] for p in nuevos_sin_vacante),
               "Apareció un pack nuevo en los años que vigilás (todavía sin vacantes, lo sigo mirando):\n\n" +
               "\n".join(describir(p) for p in nuevos_sin_vacante))

    if HEARTBEAT_HORAS and time.time() - st.get("ultimo_heartbeat", time.time()) > HEARTBEAT_HORAS * 3600:
        st["ultimo_heartbeat"] = time.time()
        avisar("💤 Vigía UADE: sigo vigilando",
               "Todo en orden, sin novedades.\n\n" + "\n".join(describir(p) for p in vig))


def procesar_falla(st, e):
    """Registra la falla y avisa si corresponde. Devuelve cuántos segundos esperar (modo loop)."""
    st["fallos"] = st.get("fallos", 0) + 1
    if isinstance(e, ErrorLogin):
        log("ERROR de login:", e)
        st["login_bloqueado_hasta"] = time.time() + 3600  # no insistir: evita bloqueos de la cuenta
        if not st.get("avisado_falla"):
            avisar("⚠️ Vigía UADE: no puedo iniciar sesión",
                   f"{e}\n\nReintento dentro de una hora. Si cambiaste la contraseña, actualizá el secret UADE_PASSWORD.")
            st["avisado_falla"] = True
        return 3600
    log(f"ERROR ({st['fallos']}):", repr(e))
    if not isinstance(e, ErrorSesion):
        traceback.print_exc()
    if st["fallos"] >= FALLOS_PARA_AVISAR and not st.get("avisado_falla"):
        avisar("⚠️ Vigía UADE: falla repetida",
               f"Falló {st['fallos']} veces seguidas. Último error:\n{e}\n\nSigo reintentando y te aviso cuando se recupere.")
        st["avisado_falla"] = True
    return min(INTERVALO_SEG * (2 ** min(st["fallos"], 4)), 1800)


def nuevo_contexto_kwargs(storage=None):
    kw = dict(locale="es-AR", timezone_id="America/Argentina/Buenos_Aires")
    if storage:
        kw["storage_state"] = storage
    return kw


# ------------------------------ Modos de ejecución ------------------------

async def main_once():
    """Una sola revisión (GitHub Actions / cron). El estado vive en STATE_DIR."""
    if not (UADE_EMAIL and UADE_PASSWORD):
        log("Faltan los secrets UADE_EMAIL / UADE_PASSWORD: no hago nada hasta que estén cargados.")
        return
    st = cargar_estado()
    if st.get("login_bloqueado_hasta", 0) > time.time():
        log("Login en pausa tras un error reciente; no se intenta hasta",
            datetime.fromtimestamp(st["login_bloqueado_hasta"], AR).strftime("%H:%M"))
        return
    estado = estado_desde(st)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=HEADLESS, args=["--disable-dev-shm-usage", "--no-sandbox"])
        context = await browser.new_context(**nuevo_contexto_kwargs(cargar_sesion()))
        try:
            pack_page = await abrir_pagina_pack(context)
            packs = await buscar(pack_page)
            procesar_exito(st, estado, packs)
            guardar_sesion(await context.storage_state())
        except Exception as e:
            procesar_falla(st, e)
        finally:
            await browser.close()
    guardar_estado(st)


async def main_loop():
    """Proceso permanente (Render worker, servidor propio)."""
    st = cargar_estado()
    estado = estado_desde(st)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=HEADLESS, args=["--disable-dev-shm-usage", "--no-sandbox"])
        context = None
        pack_page = None
        while True:
            espera = INTERVALO_SEG + random.uniform(0, JITTER_SEG)
            try:
                if pack_page is None:
                    if context:
                        await context.close()
                    context = await browser.new_context(**nuevo_contexto_kwargs(cargar_sesion()))
                    pack_page = await abrir_pagina_pack(context)
                    guardar_sesion(await context.storage_state())
                packs = await buscar(pack_page)
                procesar_exito(st, estado, packs)
            except Exception as e:
                pack_page = None  # la próxima vuelta reabre sesión
                espera = procesar_falla(st, e)
            guardar_estado(st)
            log(f"Próxima búsqueda en {int(espera)} s.")
            await asyncio.sleep(espera)


async def main():
    log(f"Vigía iniciado (modo {MODO}). Turno={TURNO} Año={ANIO_ACADEMICO} Vigilar años={VIGILAR_ANIOS} packs={VIGILAR_PACKS}.")
    if MODO == "once":
        await main_once()
    else:
        await main_loop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
