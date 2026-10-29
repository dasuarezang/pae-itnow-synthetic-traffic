# Registro de trabajo de Claude, equipo Python

Lo que hace Claude para el equipo Python (Pau, Jan, Lluc): ramas, qué cambia, cómo se ha comprobado y qué queda.
Se actualiza con cada tarea; lo más reciente va arriba. Entrega 3 Dec 2026, presentación 10 Dec 2026.

Otros agentes de Claude que trabajen en el proyecto: leed este fichero antes de empezar y añadid vuestras entradas
con el mismo formato (fecha, qué se pidió, qué cambia, pruebas, pendiente).

## Norma: informe técnico de cada cambio (Jan, 29 Oct 2026)

Cada cambio nuevo, los ya hechos y los de ahora en adelante, lleva un **informe técnico de cómo se ha implementado**,
publicado como Artifact de claude.ai con el estilo de los informes fijados del proyecto ("Informe técnico
morfeo-lab", "jar_scanner por dentro", "jmeter_plan por dentro", "log_analyzer por dentro", "Modelo de tráfico
MORFEO"). Contenido mínimo: qué se pidió y qué se decidió, arquitectura con diagramas, cómo funciona cada parte por
dentro, ficheros tocados, pruebas y límites. El enlace va en la entrada de este registro.

| Cambio | Informe | Quién |
|---|---|---|
| Botón rojo (`boton-rojo`) | [Botón rojo por dentro](https://claude.ai/artifact/Vg8RxydZUNVbCr5ZdC3K2Y) | Instancia de Jan |
| Analyzer con cualquier Spring Boot (`analyzer-spring`) | Pendiente | Instancia que hizo la rama |

Los Artifacts son privados de quien los publica: compartidlos desde su menú Share para que el equipo los abra.

## Estado de las ramas

| Rama | Qué es | Estado |
|---|---|---|
| `main` | Igual que `CodigoLimpio` (b398e59, Jan, 27 Oct). Base de las ramas nuevas. | Al día |
| `boton-rojo` | Parar una prueba y ver dónde empieza a fallar el servidor (morfeo-lab). Commits 3bc8970, 0a8b7aa y 9092db6. | Probada en kind, sin merge |
| `analyzer-spring` | El escáner encuentra los endpoints de cualquier app Spring Boot, más seis apps de prueba. Commits d0925b9 y 5b763cc. | Probada, sin merge |

Los commits de Claude para el equipo Python van a nombre de Pau Rozenkiewicz. Ningún merge a `main` sin el visto
bueno de una persona.

## 29 Oct 2026: Integración del botón rojo en kind

Instancia de Claude Code de Jan, en su PC (Windows 11 Pro, Docker Desktop 29.8.2 con WSL 2, kind 0.27.0). Se pidió:
seguir `morfeo-lab/docs/INTEGRACION-BOTON-ROJO.md` de la rama `boton-rojo`.

### Pruebas

| Paso | Resultado |
|---|---|
| 1. Tests | 192, OK (skipped=8). Hubo que instalar `requirements-dev.txt` en el venv del lab (`jsonschema`). |
| 2. `up` + `deploy` | Imagen del generador reconstruida; botón, enlace y las dos anotaciones en Grafana. |
| 3. Parada automática | Paró 8,8 s después del primer 503 al quitar PostgreSQL. Informe, `summary.json`, log de Hikari y marcas en Grafana correctos. |
| 4. Parada manual | `morfeo-lab stop` y la página del botón (GET no para, POST sí) paran y el informe dice quién y por qué. |
| 5. `--no-autostop` | La prueba llega al final con un 85,8 % de errores; el informe sigue mostrando el primer error. |

Detalle, ejecuciones y captura de Grafana: sección "Resultado de la integración" de la guía, en `boton-rojo`.

### Qué cambia (rama `boton-rojo`)

- 9092db6: la guía decía solo `scale --replicas=1` al volver a poner PostgreSQL. La base vuelve vacía (`emptyDir`) y
  las tablas las crea la app al arrancar, así que el siguiente run fallaba con `relation "cuentas" does not exist`.
  Ahora la guía reinicia la app.
- 0a8b7aa: comentario fuera de sitio en `jtl_exporter.py` (cambia el hash de la imagen del generador).

### Pendiente

- Merge de `boton-rojo` a `main`, con visto bueno.
- Página de parada sin token: un POST desde otra web abierta en el PC pararía una prueba local. Riesgo bajo; se
  cierra comprobando `Origin`.
- Informe técnico de `analyzer-spring` (norma de arriba).

## 29 Oct 2026: Analyzer con cualquier aplicación Spring Boot

Rama `analyzer-spring`. Punto del feedback de la presentación: que el escáner del `.jar` mapee los endpoints de
cualquier app Spring Boot y revisar si depende de `@…Mapping` o de las rutas `/api`.

### Cómo se comprobó

Seis aplicaciones Spring Boot 3.5 pequeñas, una por cada forma de declarar endpoints. La lista correcta la da el
propio Spring: cada app arranca con `--server.port=-1` (sin abrir puertos), imprime las rutas que ha registrado y
termina. Después se compara con `morfeo scan`.

| Aplicación de prueba | Reales | Antes | Ahora |
|---|---:|---:|---:|
| MVC clásico tipo PetClinic (formularios, context-path, `${…}`, regex, meta-anotación) | 19 | 19 | 19 |
| Interfaces tipo OpenAPI y controlador base genérico | 10 | 10 | 10 |
| WebFlux, anotado y con rutas funcionales | 12 | 2 | 12 |
| Web MVC con rutas funcionales | 6 | 0 | 6 |
| Spring Data REST (6 repositorios, uno oculto, búsquedas) | 38 | 0 | 38 |
| Controlador en otro módulo del proyecto | 3 | 1 | 3 |
| **Total** | **88** | **32** | **88** |

Respuesta al feedback: no depende de `/api`. Con anotaciones ya acertaba todo; fallaba con las otras formas de
declarar endpoints, que ahora lee.

### Qué cambia

- Rutas funcionales (`RouterFunction`) de MVC y WebFlux: `route(GET("/x"), h)`, `andRoute`, el builder con `path` y
  `nest` anidados y `nest(path("/x"), …)`. Del handler se leen `pathVariable`, `param` y `body`. Fichero nuevo
  `morfeo-python/src/morfeo/jar_scanner/functional.py`.
- Spring Data REST: repositorios publicados, ruta por anotación o plural de la entidad (`Category` da
  `/categories`), `base-path`, CRUD, paginación, búsquedas y `exported = false`. Fichero nuevo
  `morfeo-python/src/morfeo/jar_scanner/datarest.py`.
- Proyectos de varios módulos: los jars de `BOOT-INF/lib` con clases en el paquete de la clase principal entran
  solos; las librerías de terceros no. `--include-lib` sigue mandando si se usa.
- `spring.webflux.base-path` en apps WebFlux, y un aviso si la app incluye Actuator.

### Pruebas

- Tests de Python: 155 pasan (20 nuevos), 6 saltados (5 necesitan JMeter, 1 es el test obsoleto conocido).
- Con bank-api, `morfeo generate` da los mismos ficheros que antes; solo cambia un aviso en `endpoints.json`
  porque bank-api lleva Actuator.
- Para repetir la comparación: `morfeo-python/spring-samples/comprobar.sh` (o `comprobar.ps1` en Windows). Debe
  acabar en `TOTAL 88/88`.

No lee: rutas montadas en tiempo de ejecución, recursos de asociación de Spring Data REST (`/people/1/address`) y
Kotlin (sin probar). PetClinic no se pudo compilar en el entorno de Claude: no deja ejecutar builds de código
descargado.

## 29 Oct 2026: Botón rojo en el laboratorio

Rama `boton-rojo`. Punto del feedback: ver usuarios en tiempo real y parar al momento, para saber en qué endpoint y
en qué momento falla el servidor.

### Decisiones del equipo

| Tema | Decisión |
|---|---|
| Vista | Grafana tal como está (ya muestra la información por endpoint). |
| Parada | Manual y automática. |
| Parada manual | Botón en Grafana y orden `morfeo-lab stop`, además de Ctrl+C. |
| Parada automática | Más del 1 % de errores de servidor en 10 s, mínimo 3 errores. Activa por defecto; `run --no-autostop` la quita. |
| Al parar | Marca en Grafana, primer fallo, ranking de endpoints y log de la app. |

### Qué cambia

- Todas las paradas escriben `/work/.stop` en cada generador con el motivo, y JMeter para de forma limpia guardando
  los resultados.
- Grafana marca en cada gráfica el primer error de servidor (endpoint y código) y la parada (quién y por qué).
- El informe tiene una sección nueva "Where it failed": motivo, primer error, la sesión del cliente que lo recibió
  (de `trafico.json`), tabla de endpoints con errores y el log de la app alrededor del fallo. También en
  `summary.json` (`stop`, `failure`).
- Tests del lab: 192 pasan (21 nuevos), 8 saltados porque necesitan JMeter real.

**Pendiente:** probarlo en un clúster kind. En el entorno de Claude no se pudo (bloquea construir las imágenes del
lab). La guía para quien tiene el lab instalado es `morfeo-lab/docs/INTEGRACION-BOTON-ROJO.md` en la rama
`boton-rojo`. El resultado de esa integración todavía no está en GitHub.

## Pendiente y siguientes pasos

| Tema | Qué falta | Prioridad |
|---|---|---|
| Botón rojo en clúster | Hecho el 29 Oct: pasos 1 a 5 bien, subido a `boton-rojo` (9092db6). Falta el merge. | Hecho |
| Informes técnicos | Uno por cambio, como Artifact (ver la norma arriba). Falta el de `analyzer-spring`. | Obligatorio |
| Entorno Linux | Guía para Linux y prueba completa. El lanzador `morfeo-lab/morfeo-lab` no tiene permiso de ejecución en git. | Obligatorio |
| Validación con volumen real | El proyecto pide 10.000 sesiones reales o más; el log de 24 h tiene 5.521. | Obligatorio |
| Cuellos de botella | Probar el modo `steps` en el lab hasta la saturación y comprobar el diagnóstico. | Importante |
| Destino PRE | Preguntar a ITnow por su PRE (logs, métricas, permisos) antes de diseñar. | Importante |
| Merge de ramas | Revisar y unir `boton-rojo` y `analyzer-spring` a `main`, con visto bueno. | Decisión del equipo |
| IA (opcional) | Script que pasa `summary.json` a un modelo grande y devuelve el análisis. | Deseable |
