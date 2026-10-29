# Aplicaciones de prueba del escáner

Nueve aplicaciones pequeñas: seis Spring Boot 3.5, una por cada forma de declarar endpoints, y una de cada otro
framework que lee el escáner (Jersey, Quarkus y Micronaut). Sirven para comprobar que `morfeo scan` encuentra los
mismos endpoints que registra el propio framework, con aplicaciones que no son bank-api.

| Carpeta | Qué prueba | Endpoints |
|---|---|---|
| `s1-mvc` | MVC clásico al estilo PetClinic: vistas y formularios, `@InitBinder`, varias rutas en un método, prefijo de clase con variables, variable con regex, `params`, constantes, `${app.api}`, meta-anotación propia, context-path en `application.yml` | 19 |
| `s2-iface` | Interfaces con las anotaciones (como las genera OpenAPI generator) y un controlador base genérico con dos subclases | 10 |
| `s3-webflux` | WebFlux: controlador anotado y rutas funcionales (`route()`, `andRoute`, builder con `path`, `nest` estático) | 12 |
| `s4-mvcfn` | Rutas funcionales de Web MVC con `path` y `nest` anidados | 6 |
| `s5-datarest` | Spring Data REST: rutas por defecto (plurales) y con `@RepositoryRestResource`, `base-path`, búsquedas, `exported = false` | 38 |
| `s6-multi` | Proyecto de dos módulos: el controlador está en otro jar dentro de `BOOT-INF/lib` | 3 |
| `j1-jersey` | Jakarta REST con Jersey 3.1: `@ApplicationPath`, todos los métodos HTTP, variable con regex, `@BeanParam`, `@FormParam`, anotaciones en una interfaz y un localizador de subrecursos | 15 |
| `q1-quarkus` | Quarkus 3.15 (uber-jar): `@RestQuery`, `@RestForm`, variable de ruta sin anotar, `quarkus.http.root-path` y `quarkus.rest.path`, y un cliente REST (`@RegisterRestClient`) que no debe salir | 7 |
| `m1-micronaut` | Micronaut 4.6: `@Controller`, plantillas `{?max,offset}`, `uris`, cabeceras, `context-path` y un cliente `@Client` que no debe salir | 9 |

## Cómo se comprueba

```bash
./comprobar.sh          # Linux, macOS o WSL
.\comprobar.ps1         # PowerShell
```

Necesita JDK 21, Maven y `morfeo` instalado (`pip install -e .` en `morfeo-python`). El script:

1. Compila las seis aplicaciones.
2. Saca de cada framework la lista real de rutas, sin abrir ningún puerto, y la guarda en `truth/`:
   - Spring Boot: con `--dump=true --server.port=-1`, la clase `MappingDump` imprime las rutas registradas
     (controladores, rutas funcionales y Spring Data REST) y la aplicación termina.
   - Jersey: `com.example.j1.Main` recorre el modelo de recursos de Jersey.
   - Quarkus: el OpenAPI que Quarkus genera al compilar (`dump-openapi.py`).
   - Micronaut: `--dump` imprime las rutas del router de Micronaut.
3. Pasa `morfeo scan` por cada jar (salida en `out/`) y compara con `truth/` (`compare.py`).

Resultado esperado:

```
s1-mvc-1.0          19/19  missing=[] extra=[]
s2-iface-1.0        10/10  missing=[] extra=[]
s3-webflux-1.0      12/12  missing=[] extra=[]
s4-mvcfn-1.0        13/13  missing=[] extra=[]
s5-datarest-1.0     38/38  missing=[] extra=[]
s6-app-1.0           3/3   missing=[] extra=[]
j1-jersey-1.0       17/17  missing=[] extra=[]
q1-quarkus-1.0-runner   7/7   missing=[] extra=[]
m1-micronaut-1.0    10/10  missing=[] extra=[]
TOTAL 129/129
```

Con el escáner de `CodigoLimpio` (solo controladores Spring anotados y Javalin) el total era 32/119 (antes de añadir
a `s4-mvcfn` los patrones de la revisión de código: `nest(accept(...))` de la documentación de Spring, un texto
antes de la ruta, rutas devueltas por otro método y un predicado con `or`; con ellos, el escáner sin los arreglos
de la revisión daba 8/13 en `s4-mvcfn`). `j1-jersey` y `m1-micronaut` tienen parámetros array (`byte[]`,
`String[]`), que en una versión intermedia de los arreglos tumbaban el escaneo.

`truth/` se guarda en el repositorio para ver el resultado sin compilar; `comprobar` lo vuelve a generar. No cuentan
como endpoints de la aplicación: las rutas `/error` de Spring, los `HEAD`/`OPTIONS` automáticos de Spring Data REST y
el `HEAD` que el router de Micronaut añade a cada `GET`.
Los tests unitarios del escáner (`tests/jar_scanner/test_scanner_extra.py`, `test_scanner_frameworks.py` y
`test_scanner_regressions.py`) cubren los mismos casos sin Maven.
