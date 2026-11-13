"""Plan controlado en vivo (``morfeo jmeter --mode live``): el lab dice cuántos usuarios hay dentro en cada momento.

Cada hilo del grupo es **un usuario**, con un número fijo en toda la prueba (hilo × generadores + generador). El panel
del lab pide cuántos usuarios quiere de cada tipo, y un hilo está dentro si su número cae por debajo; si no, espera
sin enviar nada. Así los usuarios que muestra Grafana son los que de verdad están usando la aplicación:

- **usuarios de sesión**: siguen la cadena de Markov del perfil y sus esperas, como en los otros modos, y al acabar
  una sesión empiezan otra (un cliente nuevo, con otra cuenta). El reparto entre endpoints sale solo y se mantiene a
  cualquier carga.
- **usuarios dedicados** de un endpoint: repiten solo ese endpoint, con la espera que dan los logs después de él.

Los números (``global`` y uno por endpoint) los lee el plan cada 2 s del panel de control (propiedad ``control_url``,
la ruta ``/state``); sin ella, de las propiedades ``stress_global`` y ``stress_ep_<i>``. Un usuario que entra lo hace
en los segundos siguientes (no todos a la vez) y uno que sale termina antes su sesión. Cada generador tiene los
usuarios de sus hilos (propiedades ``morfeo_generator`` y ``morfeo_generators``); el número de hilos lo pone el lab al
lanzar (propiedad ``live_threads``) y es el máximo de usuarios a la vez.

Las cuentas: el pool (``<pool_prefix>_p<n>``) y las cuentas de los usuarios dedicados (``<rich_prefix>_p<n>``, con
saldo de sobra para que una retirada sea una retirada y no un "sin fondos") las da de alta el lab en la base de
datos antes de la prueba. Cada sesión usa la siguiente cuenta del pool de su usuario: con más usuarios, más clientes
distintos, como en la vida real.

×1 (el tráfico normal) es la media de sesiones por hora de las horas con actividad: las que llegan a un tercio de la
hora pico, o las de ``--hours``. En usuarios a la vez es esa tasa por lo que dura una sesión (ley de Little): el
panel lo usa para decir a cuántas veces el tráfico normal equivale un número de usuarios. Nada depende de una
aplicación o de unos logs concretos: los endpoints, el reparto, las esperas, la longitud de las sesiones, los
clientes distintos por hora y, con ellos, el tamaño del pool salen del perfil y de ``requests.csv``.
"""

from __future__ import annotations

import csv
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

POOL_MULTIPLIER = 1000   # el pool, si no se indica: cuentas para los clientes de ×1000
MIN_LIVE_POOL = 1_000
MAX_LIVE_POOL = 2_000_000
DEFAULT_RICH_POOL = 1_000
DEFAULT_RICH_PREFIX = "mjrich"
DEFAULT_LIVE_SECONDS = 3600
DEFAULT_LIVE_THREADS = 1000
ACTIVE_SHARE_OF_PEAK = 1 / 3   # horas con actividad: las que llegan a esta parte de la hora pico
CONTROL_REFRESH_MS = 2000      # cada cuánto se leen los usuarios pedidos
MAX_IDLE_WAIT_MS = 2000        # un hilo que no está dentro vuelve a mirar tras esta espera
ENTRY_SPREAD_MS = 3000         # un usuario que entra empieza en algún momento de estos milisegundos
SUMMARY_MS = 30000             # cada cuánto deja el plan en jmeter.log sus usuarios y sesiones
USERS_FILE = "/work/out/live-users.txt"   # usuarios dentro en este generador, para el exportador del lab

# Los scripts se escriben sin la secuencia dólar-llave (JMeter la interpretaría antes que Groovy).

GROOVY_LIVE_CONTROL = """
// Usuarios pedidos ahora: los de sesión (global) y los dedicados de cada endpoint. Un solo hilo los lee a la vez; los demás usan los
// últimos leídos. Si el panel no responde, se mantienen los últimos usuarios (y, si nunca respondió, no hay carga).
Map leerControl(Map V, Map viejo, long ahora, def props, def log) {
    int n = ((List) V.dedicadas).size()
    String url = props.getProperty('control_url', '').trim()
    double g
    double[] ep = new double[n]
    long version
    if (url.isEmpty()) {
        g = Double.parseDouble(props.getProperty('stress_global', '1').trim())
        StringBuilder firma = new StringBuilder(String.valueOf(g))
        for (int i = 0; i < n; i++) {
            ep[i] = Double.parseDouble(props.getProperty('stress_ep_' + i, '0').trim())
            firma.append('/').append(ep[i])
        }
        version = firma.toString().hashCode()
    } else {
        try {
            URLConnection con = new URL(url + '/state').openConnection()
            con.setConnectTimeout(1000)
            con.setReadTimeout(1000)
            def j = new groovy.json.JsonSlurper().parse(con.getInputStream(), 'UTF-8')
            if (j.running == false && viejo != null) {
                // the panel lost its state (a new pod) in the middle of the test: keep the last multipliers
                if (!(viejo.avisado ?: false)) {
                    log.warn('MORFEO: el panel de control dice que no hay prueba; se mantienen los últimos usuarios')
                    viejo.avisado = true
                }
                viejo.leido = ahora
                return viejo
            }
            g = (j.global ?: 0) as double
            for (int i = 0; i < n; i++) {
                def v = j.endpoints == null ? null : j.endpoints[String.valueOf(i)]
                ep[i] = (v ?: 0) as double
            }
            version = (j.version ?: 0) as long
        } catch (Exception e) {
            if (viejo != null) {
                viejo.leido = ahora
                return viejo
            }
            log.warn('MORFEO: el panel de control (' + url + ') no responde: sin carga hasta que responda')
            g = 0d
            version = -1L
        }
    }
    Map C = [leido: ahora, global: Math.max(0d, g), ep: ep, version: version]
    for (int i = 0; i < n; i++) {
        ep[i] = Math.max(0d, ep[i])
    }
    props.put('morfeo.control', C)
    return C
}
"""

GROOVY_LIVE_ARRIVAL = (
    "// Usuario en vivo: cada hilo es un usuario con un número fijo. Mira cuántos usuarios pide el panel y, si el\n"
    "// suyo cae dentro, prepara su sesión (de la cadena de Markov o de su endpoint); si no, espera fuera.\n"
    + "{loader}"
    + """
Map V = (Map) M.vivo
long ahora = System.currentTimeMillis()
def cerrojo = props.get('morfeo.control.cerrojo')
if (cerrojo == null) {
    synchronized (props) {
        cerrojo = props.get('morfeo.control.cerrojo')
        if (cerrojo == null) {
            cerrojo = new java.util.concurrent.locks.ReentrantLock()
            props.put('morfeo.control.cerrojo', cerrojo)
        }
    }
}
Map C = (Map) props.get('morfeo.control')
if (C == null) {
    cerrojo.lock()
    try {
        C = (Map) props.get('morfeo.control')
        if (C == null) {
            C = leerControl(V, null, ahora, props, log)
        }
    } finally {
        cerrojo.unlock()
    }
} else if (ahora - (long) C.leido > REFRESCO && cerrojo.tryLock()) {
    try {
        C = leerControl(V, (Map) props.get('morfeo.control'), ahora, props, log)
    } finally {
        cerrojo.unlock()
    }
}

// Usuarios pedidos, en total (todos los generadores): primero los de sesión y luego los de cada endpoint dedicado.
List D = (List) V.dedicadas
double[] ep = (double[]) C.ep
long G = (long) Math.floor((double) C.global)
long[] hasta = new long[D.size()]
long total = G
for (int i = 0; i < D.size(); i++) {
    total += (long) Math.floor(ep[i])
    hasta[i] = total
}
int generadores = Math.max(1, Integer.parseInt(props.getProperty('morfeo_generators', '1').trim()))
int generador = Integer.parseInt(props.getProperty('morfeo_generator', '0').trim())
int hilos = ctx.getThreadGroup().getNumThreads()
long u = (long) ctx.getThreadNum() * generadores + generador

// Los usuarios dentro de este generador (sus hilos con número por debajo del total), para el exportador del lab y
// el resumen: uno de cada generadores, empezando por el suyo.
long dentro = total <= generador ? 0L : Math.min((long) hilos, Math.floorDiv(total - 1L - generador, (long) generadores) + 1L)
String clave = 'morfeo.vivo.' + org.apache.jmeter.threads.JMeterContextService.getTestStartTime()
Map L = (Map) props.get(clave)
if (L == null) {
    synchronized (props) {
        L = (Map) props.get(clave)
        if (L == null) {
            L = new HashMap()
            L.sesiones = new java.util.concurrent.atomic.AtomicLong()
            L.escrito = new java.util.concurrent.atomic.AtomicLong()
            L.resumen = new java.util.concurrent.atomic.AtomicLong(ahora)
            L.maximo = new java.util.concurrent.atomic.AtomicLong()
            props.put(clave, L)
        }
    }
}
((java.util.concurrent.atomic.AtomicLong) L.maximo).accumulateAndGet(dentro, { x, y -> Math.max(x, y) })
long escrito = ((java.util.concurrent.atomic.AtomicLong) L.escrito).get()
if (ahora - escrito >= REFRESCO && ((java.util.concurrent.atomic.AtomicLong) L.escrito).compareAndSet(escrito, ahora)) {
    File f = new File(props.getProperty('live_users_file', 'FICHERO_USUARIOS'))
    if (f.getParentFile() != null && f.getParentFile().isDirectory()) {
        try {
            File tmp = new File(f.getPath() + '.tmp')
            tmp.text = String.valueOf(dentro) + System.lineSeparator()
            java.nio.file.Files.move(tmp.toPath(), f.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING)
        } catch (Exception e) {
            log.debug('MORFEO: no se pudo escribir ' + f + ': ' + e)
        }
    }
}
long resumen = ((java.util.concurrent.atomic.AtomicLong) L.resumen).get()
if (ahora - resumen >= RESUMEN && ((java.util.concurrent.atomic.AtomicLong) L.resumen).compareAndSet(resumen, ahora)) {
    // Cada 30 s, no solo al final: una prueba de estrés acaba con Stop y su tearDown puede no llegar a ejecutarse.
    log.info(String.format(Locale.ROOT, 'MORFEO: en vivo: %d usuarios dentro de %d hilos, %d sesiones empezadas',
        dentro, hilos, ((java.util.concurrent.atomic.AtomicLong) L.sesiones).get()))
}

// ¿Qué es este usuario ahora? -1 de sesión, i dedicado del endpoint i, -2 fuera.
int rol = -2
if (u < G) {
    rol = -1
} else {
    for (int i = 0; i < D.size(); i++) {
        if (u < hasta[i]) {
            rol = i
            break
        }
    }
}
String antes = vars.get('morfeo_rol')
vars.put('morfeo_rol', String.valueOf(rol))
vars.put('morfeo_u', String.valueOf(u))
if (rol == -2) {
    vars.put('morfeo_seguir', 'false')
    return ESPERA_MAX
}

vars.put('morfeo_anterior', '-1')
vars.put('morfeo_paso', '0')
vars.put('morfeo_seguir', 'true')
vars.put('morfeo_saldo', '')
((java.util.concurrent.atomic.AtomicLong) L.sesiones).incrementAndGet()
if (rol == -1) {
    // Sesión: cada sesión de este usuario es la de un cliente distinto, con la siguiente cuenta del pool.
    long k = Long.parseLong(vars.get('morfeo_sesiones') ?: '0')
    vars.put('morfeo_sesiones', String.valueOf(k + 1))
    long pool = (long) (int) V.pool
    long n = 1L + Math.floorMod(u + k * Math.max(1L, G), pool)
    vars.put('morfeo_usuario', vars.get('morfeo_prefijo_pool') + '_p' + String.format((String) M.formatoPool, n))
    vars.put('morfeo_estado', String.valueOf(sortear((List) M.inicio, rng)))
    vars.put('morfeo_fijo', '-1')
    vars.put('morfeo_pasos_fijos', '0')
} else {
    Map d = (Map) D[rol]
    int ricos = (int) V.ricos
    if (ricos > 0) {
        int n = 1 + rng.nextInt(ricos)
        vars.put('morfeo_usuario', vars.get('morfeo_prefijo_rico') + '_p' + String.format('%0' + V.rico_ancho + 'd', n))
    } else {
        int n = 1 + rng.nextInt((int) V.pool)
        vars.put('morfeo_usuario', vars.get('morfeo_prefijo_pool') + '_p' + String.format((String) M.formatoPool, n))
    }
    vars.put('morfeo_estado', String.valueOf(d.estado))
    vars.put('morfeo_fijo', String.valueOf(d.estado))
    vars.put('morfeo_pasos_fijos', String.valueOf(d.pasos))
}
// Un usuario que acaba de entrar (o de cambiar de tipo) empieza en algún momento de los próximos segundos: los que
// entran a la vez no llegan todos en el mismo milisegundo.
return antes == String.valueOf(rol) ? 0L : (long) rng.nextInt(ENTRADA)
"""
)


# La espera entre peticiones del modo en vivo: la de los logs, pero dormida a trozos de medio segundo; si el panel
# cambia lo que es este usuario, deja de esperar (y la petición que sigue es la última de su sesión).
GROOVY_LIVE_THINK = """long espera = ({
{think}
})()
long fin = System.currentTimeMillis() + espera
def hilo = ctx.getThread()
while (true) {
    long ahora = System.currentTimeMillis()
    long falta = fin - ahora
    if (falta <= 0L || !sigueVivo(hilo, ahora) || rolCambiado(props, vars, log)) {
        break
    }
    Thread.sleep(Math.min(falta, 500L))
}
return 0L

// La espera la duerme este script, no JMeter: tiene que dejarla si JMeter para el hilo (Stop, shutdown) o si llega la
// hora de fin del grupo (la duración de la prueba).
boolean sigueVivo(def hilo, long ahora) {
    if (hilo == null) {
        return true
    }
    long fin = hilo.getEndTime()
    if (fin > 0L && ahora >= fin) {
        return false
    }
    try {
        return hilo.@running as boolean
    } catch (Exception e) {
        return true
    }
}
"""

GROOVY_LIVE_SUMMARY = """// Resumen del modo en vivo de este generador, en jmeter.log y en la consola: cuántos usuarios llegó a tener dentro a
// la vez y cuántas sesiones empezaron.
String clave = 'morfeo.vivo.' + org.apache.jmeter.threads.JMeterContextService.getTestStartTime()
Map L = (Map) props.get(clave)
if (L != null) {
    String linea = String.format(Locale.ROOT, 'MORFEO: en vivo: hasta %d usuarios dentro a la vez, %d sesiones empezadas',
        ((java.util.concurrent.atomic.AtomicLong) L.maximo).get(), ((java.util.concurrent.atomic.AtomicLong) L.sesiones).get())
    log.info(linea)
    OUT.println(linea)
    props.remove(clave)
}
"""

GROOVY_LIVE_NEXT_STATE = """\
// Siguiente estado: el de la cadena de Markov o, para un usuario dedicado, el mismo endpoint hasta acabar su sesión.
Map M = (Map) props.get('morfeo.modelo').m
Random rng = (Random) vars.getObject('morfeo_rng')
String cuerpo = prev == null ? null : prev.getResponseDataAsString()
if (cuerpo != null) {
    java.util.regex.Matcher visto = java.util.regex.Pattern.compile('"saldo(_actual)?"[ ]*:[ ]*(-?[0-9][0-9.Ee+-]*)').matcher(cuerpo)
    if (visto.find()) {
        vars.put('morfeo_saldo', visto.group(2))
    }
}
int actual = Integer.parseInt(vars.get('morfeo_estado'))
int paso = Integer.parseInt(vars.get('morfeo_paso')) + 1
vars.put('morfeo_anterior', String.valueOf(actual))
vars.put('morfeo_paso', String.valueOf(paso))
int fijo = Integer.parseInt(vars.get('morfeo_fijo') ?: '-1')
if (fijo >= 0) {
    if (paso >= Integer.parseInt(vars.get('morfeo_pasos_fijos'))) {
        vars.put('morfeo_seguir', 'false')
    }
} else {
    int siguiente = sortear((List) M.filas[actual], rng)
    if (siguiente == (M.fin as int) || paso >= (M.maxPasos as int)) {
        vars.put('morfeo_seguir', 'false')
    } else {
        vars.put('morfeo_estado', String.valueOf(siguiente))
    }
}
// Si el panel ha cambiado lo que es este usuario (sale, o pasa a otro endpoint: el botón Focus), corta la sesión ya.
if (rolCambiado(props, vars, log)) {
    vars.put('morfeo_seguir', 'false')
}
""" + """
// ¿Ha cambiado el panel lo que es este usuario? -1 de sesión, i dedicado del endpoint i, -2 fuera.
// Vuelve a leer el panel si toca: con todos los hilos dentro nadie pasa por la llegada, y Focus o bajar usuarios
// tardarían lo que dura una sesión.
boolean rolCambiado(def props, def vars, def log) {
    Map C = (Map) props.get('morfeo.control')
    String antes = vars.get('morfeo_rol')
    String su = vars.get('morfeo_u')
    if (C == null || antes == null || su == null) {
        return false
    }
    long ahora = System.currentTimeMillis()
    def cerrojo = props.get('morfeo.control.cerrojo')
    if (cerrojo != null && ahora - (long) C.leido > REFRESCO && cerrojo.tryLock()) {
        try {
            Map V = (Map) ((Map) ((Map) props.get('morfeo.modelo')).m).vivo
            C = leerControl(V, (Map) props.get('morfeo.control'), ahora, props, log)
        } finally {
            cerrojo.unlock()
        }
    }
    long u = Long.parseLong(su)
    long hasta = (long) Math.floor((double) C.global)
    double[] ep = (double[]) C.ep
    int rol = u < hasta ? -1 : -2
    for (int i = 0; rol == -2 && i < ep.length; i++) {
        hasta += (long) Math.floor(ep[i])
        if (u < hasta) {
            rol = i
        }
    }
    return String.valueOf(rol) != antes
}
"""


def _num(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def active_hours(profile: dict[str, Any], hours: Sequence[int] | None) -> list[int]:
    """Las horas que definen el tráfico normal: las de ``hours`` o las que llegan a un tercio de la hora pico."""
    slots = {int(h["hour"]): h for h in (profile.get("hourly_curve") or {}).get("hours") or [] if h.get("hour") is not None}
    rates = {h: _num(s.get("sessions_per_hour")) or 0.0 for h, s in slots.items()}
    if hours is not None:
        chosen = [h for h in hours if rates.get(h, 0.0) > 0]
        if not chosen:
            raise ValueError("ninguna de las horas elegidas tiene sesiones en el perfil")
        return chosen
    peak = max(rates.values(), default=0.0)
    if peak <= 0:
        raise ValueError("el perfil no tiene sesiones por hora (hourly_curve); no se puede calcular el tráfico normal")
    return sorted(h for h, r in rates.items() if r >= peak * ACTIVE_SHARE_OF_PEAK)


def clients_per_hour(requests_csv: Path, hours: Sequence[int], timezone: str) -> float | None:
    """Clientes distintos por hora en los logs, de media en las horas elegidas (en la zona horaria del perfil). None si
    el CSV no tiene clientes identificados."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    seen: dict[tuple[str, int], set[str]] = {}
    with requests_csv.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            client = (row.get("client_id") or "").strip()
            stamp = (row.get("ts_start") or row.get("ts_end") or "").strip()
            if not client or not stamp:
                continue
            try:
                t = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone)
            except ValueError:
                continue
            if t.hour in hours:
                seen.setdefault((t.date().isoformat(), t.hour), set()).add(client)
    if not seen:
        return None
    return sum(len(c) for c in seen.values()) / len(seen)


def live_section(
    profile: dict[str, Any],
    states: Sequence[str],
    *,
    hours: Sequence[int] | None,
    pool: int | None,
    rich: int,
    session_s: float,
    mean_requests: float,
    requests_csv: Path | None = None,
) -> dict[str, Any]:
    """Lo que el plan y el lab necesitan del tráfico normal (×1), sacado de los logs: tasa de sesiones, clientes
    distintos, cada endpoint con su tasa normal y la sesión de sus usuarios dedicados, y las cuentas.

    Los clientes de ×1 son los clientes distintos por hora de ``requests.csv`` en esas horas; sin él, uno por sesión.
    El pool, si no se indica, es para ``POOL_MULTIPLIER`` veces esos clientes."""
    chosen = active_hours(profile, hours)
    slots = {int(h["hour"]): h for h in profile["hourly_curve"]["hours"]}
    per_hour = sum(_num(slots[h].get("sessions_per_hour")) or 0.0 for h in chosen) / len(chosen)
    sessions_s = per_hour / 3600.0
    mix = (profile.get("baseline") or {}).get("endpoint_mix") or {}
    endpoints = profile.get("endpoints") or {}
    # el reparto de los logs (baseline.endpoint_mix); un endpoint que no aparece en él no tiene tráfico normal
    shares = [(_num(mix.get(s)) if mix else _num((endpoints.get(s) or {}).get("share"))) or 0.0 for s in states]
    total_share = sum(shares) or 1.0
    think = (profile.get("think_time_ms") or {}).get("by_state") or {}
    steps = max(1, round(mean_requests))
    dedicated = []
    for i, (s, share) in enumerate(zip(states, shares)):
        rps = sessions_s * mean_requests * share / total_share
        think_s = (_num((think.get(s) or {}).get("mean")) or 0.0) / 1000.0
        cycle_s = steps * think_s   # una petición cada espera: lo que tarda un usuario dedicado en hacer `steps`
        dedicated.append({
            "estado": i,
            "nombre": s,
            "rps_x1": round(rps, 9),
            "sesiones_s": round(rps / steps, 9),
            "pasos": steps,
            "sesion_s": round((steps - 1) * think_s, 3),
            # peticiones por segundo de un usuario dedicado (sin contar lo que tarda la respuesta); None si no hay
            # espera en los logs: entonces va tan rápido como responda el servidor
            "rps_usuario": round(steps / cycle_s, 6) if cycle_s > 0 else None,
        })
    tz = str((profile.get("hourly_curve") or {}).get("timezone") or (profile.get("input") or {}).get("timezone") or "UTC")
    measured = clients_per_hour(requests_csv, chosen, tz) if requests_csv else None
    clients = max(1, math.ceil(measured if measured else per_hour))
    pool = pool if pool else min(MAX_LIVE_POOL, max(clients * POOL_MULTIPLIER, MIN_LIVE_POOL))
    return {
        "version": 1,
        "horas": chosen,
        "sesiones_h_x1": round(per_hour, 6),
        "sesiones_s": round(sessions_s, 9),
        "rps_x1": round(sessions_s * mean_requests, 9),
        "peticiones_sesion": round(mean_requests, 4),
        "sesion_s": round(session_s, 3),
        # usuarios a la vez con el tráfico normal (ley de Little: sesiones por segundo × lo que dura una sesión)
        "usuarios_x1": round(sessions_s * session_s, 6),
        "clientes": clients,
        "clientes_de": "requests.csv" if measured else "sesiones por hora",
        "pool": pool,
        "pool_ancho": max(4, len(str(pool))),
        "ricos": rich,
        "rico_ancho": max(4, len(str(max(rich, 1)))),
        "dedicadas": dedicated,
    }
