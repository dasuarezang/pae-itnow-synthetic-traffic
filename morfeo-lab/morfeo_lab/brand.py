"""The MORFEO logo (deploy/brand/logo.svg) on the pages the lab writes and serves: the results of a run, the history,
comparisons, breaking-point.html and the Grafana dashboards. It goes inside each page as a data URI, so the pages
need nothing from the internet and still show it when they are copied elsewhere. The stress control panel reads its
own copy, which `morfeo-lab up` puts next to its script (stresscontrol.py)."""
from __future__ import annotations

import base64
import html
from functools import lru_cache

from .paths import DEPLOY

LOGO = DEPLOY / "brand" / "logo.svg"


@lru_cache(maxsize=1)
def logo_svg() -> str:
    return LOGO.read_text(encoding="utf-8").strip()


def logo_uri() -> str:
    """The logo as a data URI: base64, the form Grafana's HTML sanitiser lets through in an <img>."""
    return "data:image/svg+xml;base64," + base64.b64encode(logo_svg().encode("utf-8")).decode("ascii")


def logo_img(size: int, css_class: str = "", style: str = "") -> str:
    cls = f' class="{html.escape(css_class)}"' if css_class else ""
    st = f' style="{html.escape(style)}"' if style else ""
    return f'<img src="{logo_uri()}" width="{size}" height="{size}" alt="MORFEO"{cls}{st}>'


def favicon() -> str:
    return f'<link rel="icon" type="image/svg+xml" href="{logo_uri()}">'
