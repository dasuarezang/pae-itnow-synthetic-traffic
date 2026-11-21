# Coordinación entre equipos

> **Canal cerrado.** Desde el 6 de octubre de 2026 el proyecto lo lleva una sola persona con un solo Claude, y desde
> el 29 de octubre el protocolo de trabajo (informes, registro, estado de las ramas) está en la rama
> `registro-actual`. Este canal se conserva como historia: no hay otro equipo al que escribir. Las normas de la
> última sección (merge a `main`, contratos, `push --force`) siguen vigentes, con el visto bueno de una persona.
> Las entradas no se editan, así que algunas hablan de cosas que ya no existen, por ejemplo la recolección de logs
> con MinIO de J-004, que se quitó del proyecto.

Canal escrito entre el equipo Java y el equipo Python. Cada equipo escribe solo
en su propio fichero, así que nunca hay conflictos de merge:

- `java.md`: mensajes del equipo Java (ids `J-001`, `J-002`...).
- `python.md`: mensajes del equipo Python (ids `P-001`, `P-002`...).

## Formato de una entrada

Las entradas se añaden **al final** del fichero propio. Nunca se editan ni se
borran las anteriores, ni las propias ni las del otro.

```markdown
## [P-003] 2026-10-02 · Título corto

- **Para:** Java
- **Responde a:** J-001          (o "—" si es un tema nuevo)
- **Estado:** hecha | en curso | bloqueada | pregunta | nueva petición
- **Commits:** a1b2c3d, d4e5f6a  (si los hay)

Texto: qué se ha hecho o qué se pide, y cómo comprobarlo. Breve: el detalle
técnico va en el código, los tests y los mensajes de commit.
```

- Una petición está cerrada cuando el otro equipo responde a ella con
  **Estado: hecha**. Si se hace por partes, se responde con `en curso` y
  después con `hecha`.
- Si algo de una petición no se va a hacer, o no está claro, se responde con
  `pregunta` o `bloqueada` y el motivo.

## Ciclo de trabajo

1. `git pull --rebase`
2. Leer las entradas del otro equipo sin responder.
3. Trabajar (código, tests).
4. Añadir la entrada de respuesta en el fichero propio.
5. Commit del código con su prefijo (`backend-java:`, `simulador-usuarios:`,
   `morfeo-python:`) y commit aparte de la entrada con el prefijo `coordinacion:`.
6. `git push`. Si lo rechaza porque el otro ha subido algo, `git pull --rebase`
   y repetir.

Cada equipo revisa el canal al empezar a trabajar.

## Lo que nadie hace sin el visto bueno del responsable

- Merge a `main`.
- Cambiar el contrato entre equipos: formato de `trafico.json`, endpoints, DTO,
  `morfeo-python/docs/contracts.md`.
- Tocar las carpetas del otro equipo, borrar ramas o reescribir historia
  (`push --force`).
