# Aplicaciones Spring Boot de prueba del escáner

Seis aplicaciones Spring Boot 3.5 pequeñas, una por cada forma de declarar endpoints. Sirven para comprobar que
`morfeo scan` encuentra los mismos endpoints que registra el propio Spring, con aplicaciones que no son bank-api.

| Carpeta | Qué prueba | Endpoints |
|---|---|---|
| `s1-mvc` | MVC clásico al estilo PetClinic: vistas y formularios, `@InitBinder`, varias rutas en un método, prefijo de clase con variables, variable con regex, `params`, constantes, `${app.api}`, meta-anotación propia, context-path en `application.yml` | 19 |
| `s2-iface` | Interfaces con las anotaciones (como las genera OpenAPI generator) y un controlador base genérico con dos subclases | 10 |
| `s3-webflux` | WebFlux: controlador anotado y rutas funcionales (`route()`, `andRoute`, builder con `path`, `nest` estático) | 12 |
| `s4-mvcfn` | Rutas funcionales de Web MVC con `path` y `nest` anidados | 6 |
| `s5-datarest` | Spring Data REST: rutas por defecto (plurales) y con `@RepositoryRestResource`, `base-path`, búsquedas, `exported = false` | 38 |
| `s6-multi` | Proyecto de dos módulos: el controlador está en otro jar dentro de `BOOT-INF/lib` | 3 |

## Cómo se comprueba

```bash
./comprobar.sh          # Linux, macOS o WSL
.\comprobar.ps1         # PowerShell
```

Necesita JDK 21, Maven y `morfeo` instalado (`pip install -e .` en `morfeo-python`). El script:

1. Compila las seis aplicaciones.
2. Arranca cada una con `--dump=true --server.port=-1`. La clase `MappingDump` de cada aplicación imprime todas las
   rutas que Spring ha registrado (controladores, rutas funcionales y recursos de Spring Data REST) y la aplicación
   termina. No se abre ningún puerto. El resultado queda en `truth/`.
3. Pasa `morfeo scan` por cada jar (salida en `out/`) y compara con `truth/` (`compare.py`).

Resultado esperado:

```
s1-mvc-1.0          19/19  missing=[] extra=[]
s2-iface-1.0        10/10  missing=[] extra=[]
s3-webflux-1.0      12/12  missing=[] extra=[]
s4-mvcfn-1.0         6/6   missing=[] extra=[]
s5-datarest-1.0     38/38  missing=[] extra=[]
s6-app-1.0           3/3   missing=[] extra=[]
TOTAL 88/88
```

Con el escáner anterior (antes de leer rutas funcionales, Spring Data REST y módulos) el total era 32/88.

`truth/` se guarda en el repositorio para ver el resultado sin compilar; `comprobar` lo vuelve a generar. Las rutas
`/error` y los métodos `HEAD`/`OPTIONS` automáticos de Spring Data REST no cuentan: no son endpoints de la aplicación.
Los tests unitarios del escáner (`tests/jar_scanner/test_scanner_extra.py`) cubren los mismos casos sin Maven.
