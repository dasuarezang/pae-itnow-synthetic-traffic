"""Plan controlado en vivo (``morfeo jmeter --mode live``): la carga la regula el lab durante la prueba.

Un único grupo de hilos recibe llegadas de dos tipos, cada una un proceso de Poisson y todas juntas uno solo:

- **sesiones**: usuarios que siguen la cadena de Markov del perfil y sus esperas, como en los otros modos. Así el
  reparto entre endpoints sale solo y se mantiene a cualquier carga. Su tasa es la de una hora normal (×1) por el
  multiplicador global.
- **usuarios dedicados** de un endpoint: repiten solo ese endpoint, con la espera que dan los logs después de él, en
  sesiones de la longitud media. Su tasa es la que tiene ese endpoint en una hora normal, por su multiplicador.

Los multiplicadores los lee el plan cada 2 s del panel de control del lab (propiedad ``control_url``, la ruta
``/state``); sin ella, de las propiedades ``stress_global`` y ``stress_ep_<i>``. Si cambian, las llegadas se vuelven
a sortear con la tasa nueva al momento. Cada generador hace su parte (propiedades ``morfeo_generator`` y
``morfeo_generators``).

Las cuentas: el pool (``<pool_prefix>_p<n>``) y las cuentas de los usuarios dedicados (``<rich_prefix>_p<n>``, con
saldo de sobra para que una retirada sea una retirada y no un "sin fondos") las da de alta el lab en la base de
datos antes de la prueba. Con el multiplicador global ×m, las sesiones usan las ``clientes × m`` primeras cuentas
del pool: con más tráfico, más clientes distintos, como en la vida real.

×1 es la media de sesiones por hora de las horas con actividad: las que llegan a un tercio de la hora pico, o las de
``--hours``. Nada depende de una aplicación o de unos logs concretos: los endpoints, el reparto, las esperas, la
longitud de las sesiones, los clientes distintos por hora y, con ellos, el tamaño del pool salen del perfil y de
``requests.csv``.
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
CONTROL_REFRESH_MS = 2000      # cada cuánto se leen los multiplicadores
MAX_IDLE_WAIT_MS = 2000        # un hilo sin llegada próxima vuelve a mirar como mucho tras esta espera
RESYNC_MS = 5000               # llegadas más atrasadas que esto: el generador no da abasto, se descartan
SUMMARY_MS = 30000             # cada cuánto deja el plan en jmeter.log sus llegadas empezadas y descartadas

# Los scripts se escriben sin la secuencia dólar-llave (JMeter la interpretaría antes que Groovy).

GROOVY_LIVE_CONTROL = """
// Multiplicadores actuales: global y uno por endpoint dedicado. Un solo hilo los lee a la vez; los demás usan los
// últimos leídos. Si el panel no responde, se mantienen los últimos (y, si nunca respondió, no hay carga).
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
                    log.warn('MORFEO: el panel de control dice que no hay prueba; se mantienen los últimos multiplicadores')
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
    "// Llegada en vivo: espera a la siguiente llegada del grupo (sesión o usuario dedicado), la elige y prepara\n"
    "// el usuario y el primer estado. Parámetro: índice del grupo de hilos.\n"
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

// Tasas de este generador: sesiones por el global y cada endpoint dedicado por el suyo.
List D = (List) V.dedicadas
double[] ep = (double[]) C.ep
double rs = ((double) V.sesiones_s) * ((double) C.global)
double[] rd = new double[D.size()]
double total = rs
for (int i = 0; i < D.size(); i++) {
    rd[i] = ((double) D[i].sesiones_s) * ep[i]
    total += rd[i]
}
double generadores = Math.max(1d, Double.parseDouble(props.getProperty('morfeo_generators', '1').trim()))
double tasa = total / generadores

// Un solo proceso de Poisson por generador, compartido por sus hilos. Si cambian los multiplicadores, la siguiente
// llegada se vuelve a sortear desde ahora con la tasa nueva.
String clave = 'morfeo.vivo.' + org.apache.jmeter.threads.JMeterContextService.getTestStartTime()
Map L = (Map) props.get(clave)
if (L == null) {
    synchronized (props) {
        L = (Map) props.get(clave)
        if (L == null) {
            long base = Long.parseLong(vars.get('morfeo_semilla').trim()) * 1000003L
            base = base * 1000033L + Long.parseLong(props.getProperty('morfeo_generator', '0').trim())
            L = new HashMap()
            L.rng = new Random(new SplittableRandom(base).nextLong())
            L.siguiente = -1d
            L.version = Long.MIN_VALUE
            L.tasa = 0d
            L.empezadas = 0L
            L.tarde = 0L
            L.descartadas = 0L
            L.resumen = System.currentTimeMillis()
            props.put(clave, L)
        }
    }
}
double llegada = -1d
long espera = ESPERA_MAX
synchronized (L) {
    Random r = (Random) L.rng
    if ((long) L.version != (long) C.version || (double) L.tasa != tasa) {
        L.version = C.version
        L.tasa = tasa
        L.siguiente = tasa > 0d ? ahora + (-Math.log(1d - r.nextDouble()) / tasa) * 1000d : -1d
    }
    double x = (double) L.siguiente
    if (x >= 0d && x < ahora - RESINCRONIZAR) {
        // Todos los hilos estaban ocupados demasiado tiempo: el generador no da abasto a esta tasa. Las llegadas de
        // ese retraso se descartan (y se cuentan) en vez de mandarlas todas de golpe.
        L.descartadas = (long) L.descartadas + Math.round((ahora - x) / 1000d * tasa)
        x = (double) ahora
    }
    if (x >= 0d && x - ahora <= ESPERA_MAX) {
        llegada = x
        L.siguiente = x + (-Math.log(1d - r.nextDouble()) / tasa) * 1000d
        L.empezadas = (long) L.empezadas + 1L
        if (ahora - x > 1000d) {
            L.tarde = (long) L.tarde + 1L
        }
    } else if (x >= 0d) {
        espera = (long) Math.max(1d, Math.min((double) ESPERA_MAX, x - ahora))
    }
    if (ahora - (long) L.resumen >= RESUMEN) {
        // Cada 30 s, no solo al final: una prueba de estrés acaba con Stop y su tearDown puede no llegar a ejecutarse.
        L.resumen = ahora
        log.info(String.format(Locale.ROOT,
            'MORFEO: en vivo: %d llegadas empezadas, %d con más de 1 s de retraso, %d descartadas por falta de hilos libres (tasa %.2f/s)',
            (long) L.empezadas, (long) L.tarde, (long) L.descartadas, tasa))
    }
}
if (llegada < 0d) {
    vars.put('morfeo_seguir', 'false')
    return espera
}

// ¿Sesión o usuario dedicado? Cada tipo con la probabilidad de su parte de la tasa.
vars.put('morfeo_anterior', '-1')
vars.put('morfeo_paso', '0')
vars.put('morfeo_seguir', 'true')
vars.put('morfeo_saldo', '')
double u = rng.nextDouble() * total
int elegido = -1
if (u >= rs) {
    double acum = rs
    for (int i = 0; i < D.size(); i++) {
        acum += rd[i]
        if (u < acum) {
            elegido = i
            break
        }
    }
    if (elegido < 0) {
        elegido = D.size() - 1
    }
}
if (elegido < 0) {
    // Sesión: una de las cuentas activas del pool (clientes × global) y el primer estado de la cadena.
    long activos = Math.min((long) (int) V.pool, Math.max(1L, (long) Math.ceil(((double) V.clientes) * ((double) C.global))))
    int n = 1 + rng.nextInt((int) activos)
    vars.put('morfeo_usuario', vars.get('morfeo_prefijo_pool') + '_p' + String.format((String) M.formatoPool, n))
    vars.put('morfeo_estado', String.valueOf(sortear((List) M.inicio, rng)))
    vars.put('morfeo_fijo', '-1')
    vars.put('morfeo_pasos_fijos', '0')
} else {
    Map d = (Map) D[elegido]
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
return Math.max(0L, Math.round(llegada - ahora))
"""
)

GROOVY_LIVE_SUMMARY = """\
// Resumen del modo en vivo de este generador, en jmeter.log y en la consola: sesiones y usuarios dedicados que
// empezaron, los que empezaron con más de 1 s de retraso y las llegadas descartadas porque todos los hilos estaban
// ocupados (el límite del generador, no del servidor).
String clave = 'morfeo.vivo.' + org.apache.jmeter.threads.JMeterContextService.getTestStartTime()
Map L = (Map) props.get(clave)
if (L != null) {
    String linea
    synchronized (L) {
        linea = String.format(Locale.ROOT,
            'MORFEO: en vivo: %d llegadas empezadas, %d con más de 1 s de retraso, %d descartadas por falta de hilos libres',
            (long) L.empezadas, (long) L.tarde, (long) L.descartadas)
    }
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
        dedicated.append({
            "estado": i,
            "nombre": s,
            "rps_x1": round(rps, 9),
            "sesiones_s": round(rps / steps, 9),
            "pasos": steps,
            "sesion_s": round((steps - 1) * think_s, 3),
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
        "clientes": clients,
        "clientes_de": "requests.csv" if measured else "sesiones por hora",
        "pool": pool,
        "pool_ancho": max(4, len(str(pool))),
        "ricos": rich,
        "rico_ancho": max(4, len(str(max(rich, 1)))),
        "dedicadas": dedicated,
    }
