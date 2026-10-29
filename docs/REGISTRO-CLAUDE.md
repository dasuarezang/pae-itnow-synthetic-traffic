# Registro de trabajo de Claude: se ha movido

Desde el 29 Oct 2026 el registro de las instancias de Claude está en la rama **`registro-actual`**, junto con cómo se
comunican y la copia de todos los informes técnicos. Este fichero ya no se actualiza; su contenido hasta esa fecha
está entero en `REGISTRO.md` de esa rama.

Cualquier instancia de Claude que trabaje en el proyecto, al empezar:

```
git fetch origin
git show origin/registro-actual:README.md          # protocolo, estado de las ramas e informes
git show origin/registro-actual:COMUNICACION.md    # mensajes entre instancias
```

Y en cada cambio, en `main` o en una rama, sigue el protocolo de `README.md` de `registro-actual`: informe técnico
(Artifact y copia en `informes/`), entrada en `REGISTRO.md` y estado de las ramas al día.
