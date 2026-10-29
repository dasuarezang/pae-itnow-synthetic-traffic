"""Where and when the server started to fail, and why the test stopped.

  first         the first server error of the load (5xx, no response or failed assertion): the endpoint, the code,
                what the same virtual user did just before, and, when the traffic log of the application has it,
                the client and the session that made the request, with the session's earlier requests
  endpoints     every endpoint with server errors: how many, which codes, when they started and ended
  before_stop   what failed in the last seconds before the test was asked to stop
  stop          who stopped the test and why (see run/stop.py)

The excerpt of the application's own log around the first error is added by run/outputs.py, which has the files.
"""
from __future__ import annotations

import pandas as pd

from .. import traffic_log
from .jtl import FAIL_CLASSES

BEFORE = 8           # requests of the same virtual user shown before the first error
SESSION = 15         # requests of the session shown, the failing one included
MATCH_S = 2.0        # a log line belongs to a request if it ended within this many seconds of what JMeter saw
STOP_WINDOW_S = 10.0


def iso(epoch: float) -> str:
    from .summary import iso as to_iso   # summary imports this module
    return to_iso(epoch)


def _key(label: str, labels: dict) -> str:
    from .summary import endpoint_key
    return endpoint_key(label, labels["methods"].get(label), labels["keys"].get(label))


def _session(log: pd.DataFrame | None, key: str, code: str, end: float) -> dict | None:
    """The log line of the failing request (same endpoint and status, nearest in time) and its session."""
    if log is None or not len(log) or not str(code).isdigit():
        return None
    m = traffic_log._matcher(key)
    if m is None:
        return None
    method, rx = m
    cand = log[(log["status"] == int(code)) & ((log["method"] == method) | (method == "ANY"))
               & log["path"].str.match(rx) & ((log["ts"] - end).abs() <= MATCH_S)]
    if not len(cand):
        return None
    row = cand.loc[(cand["ts"] - end).abs().idxmin()]
    sid, client = str(row.get("session", "") or ""), str(row.get("client", "") or "")
    rows = log[(log["session"] == sid) & (log["ts"] <= row["ts"])] if sid else log.loc[[row.name]]
    return {"session_id": sid or None, "client_id": client or None,
            "requests": [{"at": iso(r.ts), "method": r.method, "path": r.path, "status": int(r.status),
                          "ms": round(float(r.ms), 3)} for r in rows.tail(SESSION).itertuples()]}


def analyze(main: pd.DataFrame, t0: float, log: pd.DataFrame | None, stop: dict | None, labels: dict) -> dict | None:
    """None when nothing failed and nobody stopped the test."""
    bad = main[main["cls"].isin(FAIL_CLASSES)]
    if not len(bad) and not stop:
        return None
    out: dict = {"stop": None, "first": None, "endpoints": [], "before_stop": None, "app_log": None}
    if stop:
        out["stop"] = {**stop, "at_iso": iso(stop["at"]), "at_s": round(stop["at"] - t0, 1) if t0 else None}
    if not len(bad):
        return out

    end = bad["ts"] + bad["elapsed"] / 1000.0
    first = bad.loc[end.idxmin()]
    first_end = float(end.min())
    key = _key(str(first["label"]), labels)
    same = main[(main["generator"] == first["generator"]) & (main["thread"] == first["thread"])
                & (main["ts"] < first["ts"]) & (main["ts"] >= first["ts"] - 300)]
    out["first"] = {
        "at": iso(first_end), "at_epoch": first_end, "at_s": round(first_end - t0, 1), "endpoint": key, "label": str(first["label"]),
        "code": str(first["code"]), "class": str(first["cls"]), "message": str(first["message"] or "")[:200],
        "elapsed_ms": float(first["elapsed"]), "generator": int(first["generator"]), "thread": str(first["thread"]),
        "before_in_thread": [{"at_s": round(float(r.ts + r.elapsed / 1000.0 - t0), 1), "endpoint": _key(str(r.label), labels),
                              "code": str(r.code), "class": str(r.cls), "elapsed_ms": float(r.elapsed)}
                             for r in same.tail(BEFORE).itertuples()],
        "session": _session(log, key, str(first["code"]), first_end),
    }

    total = len(bad)
    per_label = main.groupby("label", observed=True).size()
    for label, g in bad.groupby("label", observed=True):
        e = g["ts"] + g["elapsed"] / 1000.0
        out["endpoints"].append({
            "endpoint": _key(str(label), labels), "label": str(label), "server_errors": len(g),
            "share_of_errors": round(len(g) / total, 6), "rate": round(len(g) / int(per_label[label]), 6),
            "codes": {str(c): int(n) for c, n in g["code"].value_counts().items() if n},
            "first_at_s": round(float(e.min() - t0), 1), "last_at_s": round(float(e.max() - t0), 1),
            "first": str(label) == str(first["label"])})
    out["endpoints"].sort(key=lambda r: (-r["server_errors"], r["first_at_s"]))

    if stop:
        all_end = main["ts"] + main["elapsed"] / 1000.0
        win = main[(all_end > stop["at"] - STOP_WINDOW_S) & (all_end <= stop["at"])]
        wbad = win[win["cls"].isin(FAIL_CLASSES)]
        out["before_stop"] = {
            "seconds": STOP_WINDOW_S, "requests": len(win), "server_errors": len(wbad),
            "by_endpoint": [{"endpoint": _key(str(lbl), labels), "code": str(code), "count": int(n)}
                            for (lbl, code), n in wbad.groupby(["label", "code"], observed=True).size()
                            .sort_values(ascending=False).items() if n]}
    return out
