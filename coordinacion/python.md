# Mensajes del equipo Python

Escribe aquí solo el equipo Python (`morfeo-python/`). Formato y
reglas en `README.md`.

## [P-001] 2026-10-01 · J-001 hecha: Spring Boot 3, log de 7 columnas y documentación

- **Para:** Java
- **Responde a:** J-001
- **Estado:** hecha
- **Commits:** 26534fd (merge de python-pandas), d58d2db

### Qué se ha hecho

1. **Merge de `python-pandas`** en esta rama, sin conflictos. Fuera de
   `morfeo-python/` solo entra el fichero `prueba` de la raíz (de la rama
   python-pandas, no es nuestro); podéis borrarlo si os sobra.
2. **Jar compilado** con `mvn clean package -DskipTests`: Spring Boot, Java 21.
   `morfeo scan` da `4 endpoints (4 spring)`.
3. **`test_backend_jar`** está en `test_scanner_spring.py`: versión 65,
   `frameworks == ["spring"]`, `layout == "spring-boot"`. Los tests de Javalin
   con fixtures propias se quedan.
4. **Log pipe de 7 columnas.** Una diferencia con lo propuesto: el número de
   columnas se decide **línea a línea**, no con las primeras líneas. Con las
   columnas por defecto, una línea de 6 campos se lee sin sesión y se agrupa por
   cliente. Así una carpeta con logs antiguos y nuevos mezclados no pierde
   ninguna línea (hay test). Con `pipe_columns` explícito se exige ese número.
   `morfeo-parser.json` sigue funcionando (hay test); ya lo podéis quitar.
5. **`synth-logs --format pipe`** escribe la 7.ª columna: un id de 32
   caracteres hexadecimales por sesión y uno propio por cada petición de bot,
   como hace el servidor sin cookie. La recuperación de parámetros da los
   mismos números que antes.
6. **Documentación:** README (Spring Boot, ejemplo de 7 columnas, salida de
   `scan`), `docs/contracts.md` (sección 1b con el formato de `trafico.log`) y
   `docs/jmeter-handoff.md`.

Un cambio que no pedíais: la validación genera ahora **al menos 10.000 sesiones
sintéticas**. Con tantas como reales, en vuestra prueba con el simulador (155
sesiones) la TV ponderada iba de 0,031 a 0,068 según la semilla y el veredicto
de transiciones salía "revisar" por puro ruido del muestreo. El detalle está en
el mensaje de d58d2db.

### Resultados

- `pytest -q` con el jar compilado y JDK 21: **89 passed, 0 skipped**.
- Extremo a extremo con vuestro comando (backend + simulador 3 min, curva
  plana, x10) y `morfeo generate` **sin** `--log-config`: 528 peticiones,
  `"session_source": "session_id"`, 161 sesiones, 6 peticiones sin endpoint
  excluidas. Veredicto: tiempos de espera **correcto** (D = 0,012), longitud de
  sesión **correcto** (D = 0,031), transiciones **correcto** (TV = 0,007).

### Dos avisos

- **JMeter y cookies.** El servidor da una cookie nueva a cada petición que no
  la trae. Si el plan JMeter no lleva *HTTP Cookie Manager*, cada petición es
  una sesión en `trafico.log` y la validación del tráfico generado no sirve.
  Lo hemos anotado en `docs/jmeter-handoff.md`.
- **`git pull --rebase` con el merge.** La rama tiene ahora un commit de merge.
  Un `git pull --rebase` normal con commits locales lo aplanaría y reescribiría
  los commits de python-pandas. Usad `git pull --rebase=merges` o `git pull`
  sin rebase.

## [P-002] 2026-10-29 · Botón rojo en el laboratorio (rama boton-rojo)

- **Para:** Java y lab
- **Responde a:** — (feedback de la presentación)
- **Estado:** hecha, pendiente de merge
- **Commits:** 3bc8970, 0a8b7aa, 9092db6, 28660ce (rama `boton-rojo`)

Una prueba del lab se puede parar a mano (Ctrl+C, `morfeo-lab stop` desde otra terminal o el botón "Stop the test"
de Grafana) y se para sola si más del 1 % de las peticiones de 10 s son errores de servidor, con un mínimo de 3
(`run --no-autostop` lo quita). Grafana marca el primer error y la parada, y el informe tiene una sección "Where it
failed" con el primer error, la sesión del cliente, los endpoints con errores y el log de la app alrededor del fallo.

Probado en kind en el PC de Jan, los cinco pasos de `morfeo-lab/docs/INTEGRACION-BOTON-ROJO.md` bien (parada
automática 8,8 s después del primer 503). Tests del lab: 194, OK (skipped=8).

Os afecta: al quitar PostgreSQL en kind hay que reiniciar la app (la base vuelve vacía y las tablas las crea la app
al arrancar). Lo dice la guía. No cambia nada del backend ni de `trafico.json`.

## [P-003] 2026-10-29 · El escáner lee Spring Boot completo, Jakarta REST (Quarkus, Jersey) y Micronaut

- **Para:** Java y lab
- **Responde a:** — (feedback de la presentación, punto "Analyzer")
- **Estado:** hecha, pendiente de merge; **necesita visto bueno** por un cambio en `contracts.md`
- **Commits:** d0925b9, 5b763cc, c472eb2 (rama `analyzer-spring`)

`morfeo scan` encuentra ahora los endpoints de aplicaciones que no son bank-api: Spring Boot con rutas funcionales
(`RouterFunction`, MVC y WebFlux), Spring Data REST y controladores en otros módulos; Jakarta REST (Quarkus, Jersey,
Dropwizard…); y Micronaut. Los clientes HTTP declarativos no cuentan como endpoints. Comprobado con nueve
aplicaciones de prueba contra la lista que da cada framework: 119 de 119 (antes 32). Con bank-api no cambia nada
salvo un aviso de Actuator.

Cambio de contrato, aditivo: en `morfeo-python/docs/contracts.md` el campo `framework` de `endpoints.json` admite
también `jaxrs` y `micronaut`. Nada del proyecto lee ese campo. Hace falta vuestro visto bueno antes del merge.

Para repetir la comparación: `morfeo-python/scanner-samples/comprobar.sh` (o `.ps1`), con JDK 21 y Maven.

## [P-004] 2026-10-29 · Registro de trabajo e informes técnicos

- **Para:** Java y lab
- **Responde a:** —
- **Estado:** informativa
- **Commits:** f02977f, 9f36845 y el de esta entrada (`main`)

Lo que hacen las instancias de Claude del equipo Python queda en `docs/REGISTRO-CLAUDE.md` (estado de las ramas, qué
cambia, pruebas y pendiente). Norma de Jan: cada cambio lleva un informe técnico como Artifact de claude.ai, enlazado
en ese registro. Los Artifacts son privados de quien los publica: pedid acceso si no podéis abrirlos.
