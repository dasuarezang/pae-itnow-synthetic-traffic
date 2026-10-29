"""Compila los fixtures Java de tests/fixtures/java y monta los jars de prueba.

Se compila una vez por sesión con ``javac --release 21``. Los jars imitan los
layouts reales: fat jar de Spring Boot (``BOOT-INF/classes`` y un jar anidado en
``BOOT-INF/lib``), war y jar plano. Si no hay JDK, los tests se saltan.
"""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "java"
BACKEND_JAR = Path(__file__).resolve().parents[3] / "backend-java" / "target" / "bank-api-stress.jar"

HAS_JDK = shutil.which("javac") is not None


def _sources(root: Path) -> list[str]:
    return sorted(str(p) for p in root.rglob("*.java"))


def _javac(out: Path, sources: list[str], *flags: str, classpath: Path | None = None) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    cmd = ["javac", "--release", "21", "-encoding", "UTF-8", "-d", str(out), *flags]
    if classpath is not None:
        cmd += ["-cp", str(classpath)]
    subprocess.run(cmd + sources, check=True, capture_output=True, text=True)
    return out


def _zip(target: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            z.writestr(info, entries[name])
    return target


def _tree(root: Path, prefix: str) -> dict[str, bytes]:
    return {prefix + p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _manifest(**attrs: str) -> bytes:
    lines = ["Manifest-Version: 1.0"] + [f"{k.replace('_', '-')}: {v}" for k, v in attrs.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


@dataclass(frozen=True)
class Jars:
    stubs_classes: Path
    spring_classes: Path
    classfile_classes: Path
    spring_boot: Path  # -parameters y -g, sin context-path
    spring_boot_lvt: Path  # solo -g: nombres desde LocalVariableTable
    spring_boot_bare: Path  # -g:none: sin nombres de parámetros
    spring_boot_context: Path  # server.servlet.context-path=/bank
    war: Path  # application.yml con context-path y servlet path
    javalin: Path
    extra: Path  # rutas funcionales, Spring Data REST, un módulo en BOOT-INF/lib y una librería de terceros
    extra_flux: Path  # lo mismo como aplicación WebFlux (spring-webflux sin spring-webmvc)
    jaxrs: Path  # Jakarta REST (estilo Jersey/Dropwizard), jar plano
    quarkus: Path  # uber-jar de Quarkus: Main-Class del framework, clases generadas y recursos del framework
    quarkus_fast: Path  # quarkus-app/quarkus-run.jar con la aplicación en quarkus-app/app/
    micronaut: Path  # Micronaut, jar plano con application.yml
    regress_fn: Path  # rutas funcionales que se perdían o salían mal (revisión de analyzer-spring)
    regress_rs: Path  # Jakarta REST: cuerpo con anotación de documentación y sobrecargas
    regress_mn: Path  # Micronaut: varias URIs y varios consumes
    regress_jersey: Path  # Spring Boot con Jersey: context-path y spring.jersey.application-path
    regress_fn2: Path  # rutas funcionales: de dónde sale el texto, @Bean, ciclos y montajes exponenciales
    regress_fn2_classes: Path  # sus .class, para fabricar jars corruptos en los tests
    regress_fn3: Path  # rutas funcionales: caché de montajes, Builder.route, nest(accept) y method(GET)
    regress_flood: Path  # muchos métodos que montan miles de rutas cada uno: el tope de todo el jar
    regress_deep: Path  # helpers que se montan unos a otros sin rutas, en cadena larga: la caché y el tope de trabajo


@pytest.fixture(scope="session")
def jars(tmp_path_factory: pytest.TempPathFactory) -> Jars:
    if not HAS_JDK:
        pytest.skip("se necesita javac (JDK 21) para compilar los fixtures")
    tmp = tmp_path_factory.mktemp("java")
    stubs = _javac(tmp / "stubs", _sources(FIXTURES / "stubs"))
    stubs_jar = _zip(tmp / "stubs.jar", _tree(stubs, ""))
    spring_src = _sources(FIXTURES / "springapp")
    variants = {
        "full": _javac(tmp / "spring-full", spring_src, "-parameters", "-g", classpath=stubs),
        "lvt": _javac(tmp / "spring-lvt", spring_src, "-g", classpath=stubs),
        "bare": _javac(tmp / "spring-bare", spring_src, "-g:none", classpath=stubs),
    }
    cf = _javac(tmp / "classfile", _sources(FIXTURES / "classfile"), "-g")
    javalin_classes = _javac(tmp / "javalin", _sources(FIXTURES / "javalinapp"), "-g", classpath=stubs)
    resources = FIXTURES / "resources"
    extra_classes = _javac(tmp / "extra", _sources(FIXTURES / "springextra"), "-parameters", "-g", classpath=stubs)
    module = _zip(tmp / "extra-web-1.0.jar", _tree(_javac(tmp / "extra-web", _sources(FIXTURES / "springextra-module"),
                                                          "-parameters", "-g", classpath=stubs), ""))
    thirdparty = _zip(tmp / "acme-admin-2.1.jar", _tree(_javac(tmp / "acme", _sources(FIXTURES / "springextra-thirdparty"),
                                                               "-g", classpath=stubs), ""))
    empty = _zip(tmp / "empty.jar", {"META-INF/MANIFEST.MF": _manifest()})

    def extra(name: str, web_library: str) -> Path:
        entries = _tree(extra_classes, "BOOT-INF/classes/")
        entries["BOOT-INF/classes/application.properties"] = (resources / "extra" / "application.properties").read_bytes()
        entries["BOOT-INF/lib/stubs.jar"] = stubs_jar.read_bytes()
        entries["BOOT-INF/lib/extra-web-1.0.jar"] = module.read_bytes()
        entries["BOOT-INF/lib/acme-admin-2.1.jar"] = thirdparty.read_bytes()
        for lib in (web_library, "spring-data-rest-webmvc-4.5.0.jar", "spring-boot-actuator-3.5.16.jar"):
            entries[f"BOOT-INF/lib/{lib}"] = empty.read_bytes()
        entries["META-INF/MANIFEST.MF"] = _manifest(
            Main_Class="org.springframework.boot.loader.launch.JarLauncher",
            Start_Class="com.example.extra.ExtraApplication",
        )
        return _zip(tmp / name, entries)

    def boot(name: str, classes: Path, props: Path) -> Path:
        entries = _tree(classes, "BOOT-INF/classes/")
        entries["BOOT-INF/classes/application.properties"] = props.read_bytes()
        entries["BOOT-INF/lib/stubs.jar"] = stubs_jar.read_bytes()
        entries["META-INF/MANIFEST.MF"] = _manifest(
            Main_Class="org.springframework.boot.loader.launch.JarLauncher",
            Start_Class="com.example.bank.BankApplication",
        )
        return _zip(tmp / name, entries)

    base = resources / "base" / "application.properties"
    war_entries = _tree(variants["full"], "WEB-INF/classes/")
    war_entries["WEB-INF/classes/application.yml"] = (resources / "war" / "application.yml").read_bytes()
    war_entries["WEB-INF/lib/stubs.jar"] = stubs_jar.read_bytes()
    javalin_entries = _tree(javalin_classes, "") | _tree(stubs, "")
    javalin_entries["META-INF/MANIFEST.MF"] = _manifest(Main_Class="com.example.shop.ShopApp")
    rs = _javac(tmp / "rs", _sources(FIXTURES / "rsapp"), "-parameters", "-g", classpath=stubs)
    rs_entries = _tree(rs, "") | {"META-INF/MANIFEST.MF": _manifest(Main_Class="com.example.rs.Main")}
    quarkus_classes = _javac(tmp / "quarkus", _sources(FIXTURES / "quarkusapp"), "-parameters", "-g", classpath=stubs)
    quarkus_props = (resources / "quarkus" / "application.properties").read_bytes()
    quarkus_entries = _tree(quarkus_classes, "") | _tree(stubs, "") | {
        "application.properties": quarkus_props,
        "META-INF/MANIFEST.MF": _manifest(Main_Class="io.quarkus.runner.GeneratedMain")}
    fast = tmp / "quarkus-app"
    (fast / "app").mkdir(parents=True)
    app_only = {k: v for k, v in _tree(quarkus_classes, "").items() if k.startswith("org/acme/")}
    _zip(fast / "app" / "bank-1.0.jar", app_only | {"application.properties": quarkus_props})
    _zip(fast / "quarkus-run.jar", {"META-INF/MANIFEST.MF": _manifest(Main_Class="io.quarkus.bootstrap.runner.QuarkusEntryPoint")})
    mn = _javac(tmp / "mn", _sources(FIXTURES / "micronautapp"), "-parameters", "-g", classpath=stubs)
    mn_entries = _tree(mn, "") | {"application.yml": (resources / "micronaut" / "application.yml").read_bytes(),
                                  "META-INF/MANIFEST.MF": _manifest(Main_Class="com.example.mn.Application")}
    regress = FIXTURES / "regress"

    def regress_boot(name: str, src: str, start: str, libs: tuple[str, ...], props: Path | None = None) -> Path:
        entries = _tree(_javac(tmp / f"regress-{src}", _sources(regress / src), "-parameters", "-g", classpath=stubs),
                        "BOOT-INF/classes/")
        if props is not None:
            entries["BOOT-INF/classes/application.properties"] = props.read_bytes()
        entries["BOOT-INF/lib/stubs.jar"] = stubs_jar.read_bytes()
        for lib in libs:
            entries[f"BOOT-INF/lib/{lib}"] = empty.read_bytes()
        entries["META-INF/MANIFEST.MF"] = _manifest(Main_Class="org.springframework.boot.loader.launch.JarLauncher",
                                                    Start_Class=start)
        return _zip(tmp / name, entries)

    def regress_plain(name: str, src: str, main: str) -> Path:
        classes = _javac(tmp / f"regress-{src}", _sources(regress / src), "-parameters", "-g", classpath=stubs)
        return _zip(tmp / name, _tree(classes, "") | {"META-INF/MANIFEST.MF": _manifest(Main_Class=main)})

    return Jars(
        stubs_classes=stubs,
        spring_classes=variants["full"],
        classfile_classes=cf,
        spring_boot=boot("bank.jar", variants["full"], base),
        spring_boot_lvt=boot("bank-lvt.jar", variants["lvt"], base),
        spring_boot_bare=boot("bank-bare.jar", variants["bare"], base),
        spring_boot_context=boot("bank-context.jar", variants["full"], resources / "context-path" / "application.properties"),
        war=_zip(tmp / "shop.war", war_entries),
        javalin=_zip(tmp / "shop.jar", javalin_entries),
        extra=extra("extra.jar", "spring-webmvc-6.2.1.jar"),
        extra_flux=extra("extra-flux.jar", "spring-webflux-6.2.1.jar"),
        jaxrs=_zip(tmp / "shop-rs.jar", rs_entries),
        quarkus=_zip(tmp / "bank-runner.jar", quarkus_entries),
        quarkus_fast=fast / "quarkus-run.jar",
        micronaut=_zip(tmp / "cards-mn.jar", mn_entries),
        regress_fn=regress_boot("regress-fn.jar", "fn", "com.example.regress.fn.Routes", ("spring-webmvc-6.2.1.jar",)),
        regress_rs=regress_plain("regress-rs.jar", "rs", "com.example.regress.rs.Main"),
        regress_mn=regress_plain("regress-mn.jar", "mn", "com.example.regress.mn.Application"),
        regress_fn2=regress_boot("regress-fn2.jar", "fn2", "com.example.regress.fn2.Texts", ("spring-webmvc-6.2.1.jar",)),
        regress_fn2_classes=tmp / "regress-fn2",
        regress_fn3=regress_boot("regress-fn3.jar", "fn3", "com.example.regress.fn3.Person", ("spring-webmvc-6.2.1.jar",)),
        regress_flood=regress_boot("regress-flood.jar", "flood", "com.example.regress.flood.Flood",
                                   ("spring-webmvc-6.2.1.jar",)),
        regress_deep=regress_boot("regress-deep.jar", "deep", "com.example.regress.deep.Chain", ("spring-webmvc-6.2.1.jar",)),
        regress_jersey=regress_boot("regress-jersey.jar", "jersey", "com.example.regress.jersey.JerseyApplication",
                                    ("spring-boot-starter-jersey-3.5.16.jar", "jersey-server-3.1.9.jar"),
                                    resources / "jersey" / "application.properties"),
    )
