# Integración del botón rojo (rama `boton-rojo`)

Guía para quien tenga el lab instalado (kind, Docker y JMeter) y para su instancia de Claude Code. La rama sale de
`CodigoLimpio` y solo toca `morfeo-lab/`. El código está hecho y probado con tests unitarios (192 pasan, 8 saltados
porque necesitan JMeter real), pero **no se ha probado en un clúster**: eso es lo que falta y lo que pide esta guía.

## Qué se pidió

Del feedback de la presentación: poder parar una prueba al momento y ver exactamente en qué endpoint y en qué momento
empieza a fallar el servidor. Decisiones tomadas con el equipo Python:

| Tema | Decisión |
|---|---|
| Vista en Grafana | La que ya existe (por endpoint); no se añaden paneles de logs. |
| Parada | Manual y automática. |
| Parada manual | Botón en Grafana y orden en la terminal, además del Ctrl+C. |
| Parada automática | Más del 1 % de errores de servidor en 10 s, con un mínimo de 3 errores. Activa por defecto; `run --no-autostop` la quita. |
| Al parar | Marca en Grafana, primer fallo, ranking de endpoints y log de la app alrededor del fallo. |

## Qué cambia

**Parar.** Todas las formas acaban igual: el lab escribe `/work/.stop` en cada generador con el motivo en JSON, y
`entrypoint.sh` (sin cambios) para JMeter de forma limpia.

| Forma | Cómo |
|---|---|
| Ctrl+C | Igual que antes, ahora con motivo. |
| `morfeo-lab stop [--reason texto]` | Desde cualquier terminal. Escribe la petición en los pods; el `run` que lanzó la prueba la detecta en menos de 5 s, recoge y analiza. |
| Botón "Stop the test" en Grafana | Abre `http://localhost:7071/stop`, una página que sirve `morfeo-lab run` mientras corre. GET solo enseña la página; el botón hace POST. |
| Parada automática | En el bucle que vigila la prueba (`run/generators.py`, `watch`), con las métricas que ya publican los generadores. |
| Límite de tiempo | `generators.max_duration`, como antes, ahora con motivo. |

Con varios escenarios en una ejecución, una parada manual se salta los escenarios que quedan; una automática solo
termina el suyo.

**Ver dónde falla.**

- Grafana: dos marcas en todas las gráficas, "First server error" (endpoint y código) y "Test stopped" (quién y por
  qué). Salen de dos métricas nuevas del exportador: `morfeo_first_server_error_seconds` y
  `morfeo_stop_requested_seconds`.
- Informe HTML: sección nueva "Where it failed" con el motivo de la parada, el primer error, la sesión que lo recibió
  (cliente, sesión y sus peticiones anteriores, sacadas de `trafico.json`), la tabla de endpoints con errores y las
  líneas WARN/ERROR del log de la app.
- `summary.json`: claves nuevas `stop` y `failure` (documentadas en `docs/SUMMARY.md` y en el schema). No cambia
  `schema_version` porque solo se añaden claves.
- Terminal: bloque "Where it failed" en el resumen.
- Fichero `app/around-first-error.log`: salida de consola de cada réplica desde 10 s antes del primer error hasta la
  parada.

**Ficheros.** Nuevos: `morfeo_lab/run/stop.py`, `morfeo_lab/analysis/failure.py`, `tests/test_stop.py`. Cambiados:
`run/generators.py`, `run/execute.py`, `run/__init__.py`, `run/outputs.py`, `analysis/summary.py`, `analysis/jtl.py`
(columna `thread`), `traffic_log.py` (columnas `client` y `session`), `dashboard.py`, `report/pages.py`,
`report/style.py`, `cli.py`, `config.py`, `config/lab.yaml` (`autostop` y `cluster.ports.stop`),
`images/generator/jtl_exporter.py`, documentación y `CHANGELOG.md` (versión 1.1.0).

## Pasos de la integración

Los comandos están en PowerShell; en Linux son iguales salvo las rutas.

### 1. Tests sin clúster

```powershell
git fetch origin
git checkout boton-rojo
Set-Location morfeo-lab
.\.venv\Scripts\Activate.ps1
python -m unittest discover -s tests
```

Esperado: `OK (skipped=8)`, 192 tests.

### 2. Actualizar el lab

El exportador va dentro de la imagen del generador y el panel de Grafana se instala con `up`, así que hay que
ejecutarlo de nuevo:

```powershell
morfeo-lab up
morfeo-lab deploy bank-api
```

`up` debe reconstruir la imagen del generador. Comprobad en Grafana que arriba a la derecha aparece "Stop the test"
y en la fila Overview un botón rojo.

### 3. Parada automática (la prueba principal)

En una terminal:

```powershell
morfeo-lab run scenarios\plan-demo-10min.jmx --generators 1 --tag autostop
```

Al arrancar debe mostrar las líneas `Stop` y `Autostop`. Cuando lleve unos 2 minutos, en otra terminal, quitad la base
de datos para que la app empiece a dar 503:

```powershell
kubectl -n morfeo-app scale deployment/postgres --replicas=0
```

Esperado:
- En unos 10 a 15 s, la primera terminal dice "Automatic stop", con el porcentaje de errores, el endpoint con más
  errores y el código, y la prueba termina sola.
- En Grafana, con el run seleccionado: una marca "First server error" y otra "Test stopped" en las gráficas.
- En el informe (`morfeo-lab open`): la sección "Where it failed" con el primer 503, la sesión, la tabla de endpoints y
  el log de la app (deberían salir errores de conexión con la base de datos, del pool Hikari).

Después volved a poner la base de datos:

```powershell
kubectl -n morfeo-app scale deployment/postgres --replicas=1
```

### 4. Parada manual

Lanzad otra vez el plan (`--tag manual-terminal`) y a los 1 o 2 minutos, desde otra terminal:

```powershell
morfeo-lab stop --reason "prueba de parada desde la terminal"
```

Repetid con `--tag manual-grafana` pulsando el botón rojo de Grafana y confirmando en la página que se abre. En los
dos casos el informe debe decir quién paró y la marca "Test stopped" debe salir en Grafana. Sin errores de servidor,
la sección "Where it failed" solo muestra la parada.

### 5. Sin parada automática

Repetid el paso 3 con `--no-autostop`: la prueba no se para sola, la línea en vivo marca los errores en rojo y el
informe sigue mostrando el primer error y la tabla de endpoints.

## Qué revisar si algo falla

| Síntoma | Dónde mirar |
|---|---|
| No aparece el botón en Grafana | `morfeo-lab up` no se ejecutó después de cambiar de rama; o Grafana guardó la versión anterior del panel (recargad la página). |
| La página del botón no abre | Puerto 7071 ocupado: `run` lo avisa al empezar. Cambiadlo en `config/lab.yaml`, `cluster.ports.stop`, y ejecutad `up` de nuevo para que el botón apunte al puerto nuevo. |
| No hay marcas en Grafana | En Prometheus, buscad `morfeo_stop_requested_seconds` y `morfeo_first_server_error_seconds`. Si no existen, la imagen del generador es la antigua. |
| La prueba no se para sola | Mirad cuántos errores hay en 10 s: hacen falta más del 1 % y al menos 3. `autostop` en `config/lab.yaml`. |
| La sesión del primer error sale vacía | El primer error fue "sin respuesta" (no queda en el log de la app) o el log de la app no es `trafico.json`. En ese caso el informe enseña lo que hizo el mismo usuario virtual según JMeter. |
| El log de la app sale vacío | La consola de la app no empieza las líneas con fecha ISO (`2026-10-29T10:15:30.123Z`). Ver `_stamp` en `run/outputs.py`. |

## Para la instancia de Claude Code que haga la integración

- Trabaja en la rama `boton-rojo`. No hagas merge a `main` ni a `CodigoLimpio`: eso lo decide una persona.
- Ejecuta los pasos 1 a 5 con tu persona y apunta, para cada uno, si salió lo esperado. Guarda la carpeta
  `results/<run>` de los pasos 3 y 4, o al menos el `summary.json` y una captura de Grafana con las marcas.
- Si algo falla, arréglalo en esta misma rama con un commit pequeño, ejecuta los tests del paso 1 y explica el cambio
  en el mensaje del commit.
- Al terminar, añade al final de este fichero una sección "Resultado de la integración" con la fecha, la máquina,
  lo que funcionó, lo que se arregló y lo que queda pendiente.

## Pendiente conocido, fuera de esta rama

- En git, el lanzador de Linux `morfeo-lab/morfeo-lab` no tiene permiso de ejecución y `./morfeo-lab` da "Permission
  denied". Se arregla con `git update-index --chmod=+x morfeo-lab/morfeo-lab`. Es del punto "Entorno Linux" del
  feedback; no se ha tocado aquí.
