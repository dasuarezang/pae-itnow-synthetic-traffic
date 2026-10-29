# Registro de trabajo de Claude, equipo Python

Lo que hace Claude para el equipo Python (Pau, Jan, Lluc): ramas, qué cambia, cómo se ha comprobado y qué queda.
Se actualiza con cada tarea; lo más reciente va arriba. Entrega 3 Dec 2026, presentación 10 Dec 2026.

Otros agentes de Claude que trabajen en el proyecto: leed este fichero antes de empezar y añadid vuestras entradas
con el mismo formato (fecha, qué se pidió, qué cambia, pruebas, pendiente).

## Estado de las ramas

| Rama | Qué es | Estado |
|---|---|---|
| `main` | Igual que `CodigoLimpio` (b398e59, Jan, 27 Oct). Base de las ramas nuevas. | Al día |
| `boton-rojo` | Parar una prueba y ver dónde empieza a fallar el servidor (morfeo-lab). Commit 3bc8970. | Falta probar en clúster |
| `analyzer-spring` | El escáner encuentra los endpoints de cualquier app Spring Boot, más seis apps de prueba. Commits d0925b9 y 5b763cc. | Probada, sin merge |

Los commits de Claude para el equipo Python van a nombre de Pau Rozenkiewicz. Ningún merge a `main` sin el visto
bueno de una persona.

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
| Botón rojo en clúster | Resultado de la integración (pasos 1 a 5 de la guía), subido a `boton-rojo`. | En curso |
| Entorno Linux | Guía para Linux y prueba completa. El lanzador `morfeo-lab/morfeo-lab` no tiene permiso de ejecución en git. | Obligatorio |
| Validación con volumen real | El proyecto pide 10.000 sesiones reales o más; el log de 24 h tiene 5.521. | Obligatorio |
| Cuellos de botella | Probar el modo `steps` en el lab hasta la saturación y comprobar el diagnóstico. | Importante |
| Destino PRE | Preguntar a ITnow por su PRE (logs, métricas, permisos) antes de diseñar. | Importante |
| Merge de ramas | Revisar y unir `boton-rojo` y `analyzer-spring` a `main`, con visto bueno. | Decisión del equipo |
| IA (opcional) | Script que pasa `summary.json` a un modelo grande y devuelve el análisis. | Deseable |
