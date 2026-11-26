"""Pruebas de --mode live: el tráfico normal (x1), el plan regulado en vivo y JMeter real si está instalado."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from morfeo.jmeter_plan import live
from morfeo.jmeter_plan import plan as mj

from .test_plan import BOT, CREAR, RETIRADA, SALDO, bank_endpoints, bank_profile, embedded_model, jmeter_main, prop, run_jmeter


def live_plan(**kw) -> mj.Plan:
    opts = {"mode": "live", "pool_size": 1000, "max_threads": 30, "live_seconds": 6, **kw}
    return mj.convert(bank_profile(), bank_endpoints(), mj.Options(**opts))


def test_normal_traffic_is_the_mean_of_the_hours_with_activity():
    # hours 9, 10, 11 and 14 have 100, 300, 200 and 50 sessions/h: a third of the peak (100) leaves out 14
    v = live_plan().model["vivo"]
    assert v["horas"] == [9, 10, 11]
    assert v["sesiones_h_x1"] == pytest.approx(200.0)
    assert v["sesiones_s"] == pytest.approx(200.0 / 3600)
    assert v["clientes"] == 200
    assert live_plan(hours=[10]).model["vivo"]["sesiones_h_x1"] == pytest.approx(300.0)
    with pytest.raises(ValueError, match="ninguna de las horas"):
        live_plan(hours=[3])


def test_each_endpoint_keeps_its_share_and_its_dedicated_users_their_pace():
    v = live_plan().model["vivo"]
    states = live_plan().states
    assert [d["nombre"] for d in v["dedicadas"]] == states
    assert sum(d["rps_x1"] for d in v["dedicadas"]) == pytest.approx(v["rps_x1"], rel=1e-6)
    for d in v["dedicadas"]:
        assert d["pasos"] == max(1, round(v["peticiones_sesion"]))
        assert d["sesiones_s"] * d["pasos"] == pytest.approx(d["rps_x1"], rel=1e-6)   # same req/s per user as the logs
    profile = bank_profile()
    profile["baseline"] = {"endpoint_mix": {SALDO: 0.5, RETIRADA: 0.3, CREAR: 0.2}}
    p = mj.convert(profile, bank_endpoints(), mj.Options(mode="live"))
    shares = {d["nombre"]: d["rps_x1"] / p.model["vivo"]["rps_x1"] for d in p.model["vivo"]["dedicadas"]}
    assert shares[SALDO] == pytest.approx(0.5) and shares[RETIRADA] == pytest.approx(0.3) and shares[BOT] == 0.0


def test_the_live_plan_has_no_setup_and_one_group_driven_by_the_panel():
    plan = live_plan()
    root = ET.fromstring(plan.xml)
    assert not list(root.iter("SetupThreadGroup"))   # the lab seeds the accounts in the database
    groups = list(root.iter("ThreadGroup"))
    assert len(groups) == 1
    assert prop(groups[0], "ThreadGroup.num_threads") == "${__P(live_threads,30)}"   # the lab sets the threads
    assert prop(groups[0], "ThreadGroup.duration") == "6"
    model = embedded_model(root)
    assert model["vivo"]["pool"] == 1000 and model["pool_ancho"] == model["vivo"]["pool_ancho"]
    text = plan.xml.decode("utf-8")
    assert "control_url" in text and "morfeo_generators" in text   # the lab reads it as a plan that splits its own load
    assert mj.VAR_RICH_PREFIX in text
    assert plan.pool_filter is None and plan.groups == []


def test_each_generator_draws_its_own_sessions_and_ids():
    # the lab runs independent JMeter processes: morfeo_generator goes into the seed and the prefix of new ids
    assert "morfeo_generator" in mj.GROOVY_LOADER and "'g' + generador" in mj.GROOVY_LOADER


def test_a_panel_that_lost_its_state_does_not_stop_the_load():
    assert "j.running == false && viejo != null" in live.GROOVY_LIVE_CONTROL


def test_users_of_normal_traffic_follow_littles_law():
    v = live_plan().model["vivo"]
    assert v["usuarios_x1"] == pytest.approx(v["sesiones_s"] * v["sesion_s"], rel=1e-4)
    for d in v["dedicadas"]:
        if d["rps_usuario"] is not None:   # one request every think time of the logs
            assert d["rps_usuario"] > 0


def test_live_scripts_have_no_jmeter_variables():
    assert "$" + "{" not in mj.live_arrival_script()
    for script in (live.GROOVY_LIVE_CONTROL, live.GROOVY_LIVE_NEXT_STATE):
        assert "$" + "{" not in script


def test_cli_defaults_for_live(tmp_path, capsys):
    out = tmp_path / "live.jmx"
    profile, endpoints = tmp_path / "p.json", tmp_path / "e.json"
    import json
    profile.write_text(json.dumps(bank_profile()), encoding="utf-8")
    endpoints.write_text(json.dumps(bank_endpoints()), encoding="utf-8")
    assert jmeter_main([str(profile), str(endpoints), "--mode", "live", "-o", str(out)]) == 0
    root = ET.fromstring(out.read_bytes())
    threads = prop(next(root.iter("ThreadGroup")), "ThreadGroup.num_threads")
    assert threads == "${__P(live_threads," + str(live.DEFAULT_LIVE_THREADS) + ")}"
    v = embedded_model(root)["vivo"]
    assert v["clientes_de"] == "sesiones por hora" and v["pool"] == v["clientes"] * live.POOL_MULTIPLIER   # from the logs
    assert "morfeo-lab stress" in capsys.readouterr().out
    assert jmeter_main([str(profile), str(endpoints), "--mode", "live", "--pool-only", "-o", str(out)]) == 1


def test_clients_and_pool_come_from_the_logs(tmp_path):
    # 3 distinct clients at 10:00 and 1 at 11:00 (UTC, the profile's zone); 09:00 has none in this log
    csv_path = tmp_path / "requests.csv"
    lines = ["session_id,client_id,seq,ts_start,ts_end,method,path"]
    for i, (client, stamp) in enumerate([("a", "10:01"), ("b", "10:20"), ("c", "10:40"), ("a", "10:50"), ("d", "11:05"),
                                         ("x", "03:00")]):
        lines.append(f"s{i},{client},0,2026-09-23T{stamp}:00Z,2026-09-23T{stamp}:01Z,GET,/api/saldo/{{id}}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    v = live_plan(pool_size=0, requests_csv=csv_path).model["vivo"]
    assert v["clientes_de"] == "requests.csv"
    assert v["clientes"] == 2   # mean of 3 and 1 over the hours of activity that have clients
    assert v["pool"] == max(live.MIN_LIVE_POOL, 2 * live.POOL_MULTIPLIER)
    assert live_plan(pool_size=0).model["vivo"]["clientes"] == 200   # without the log: one client per session


def _index(plan: mj.Plan, state: str) -> int:
    return plan.states.index(state)


def test_jmeter_only_the_forced_endpoint(tmp_path):
    plan = live_plan(max_threads=40)
    i = _index(plan, RETIRADA)
    log, rows, _ = run_jmeter(tmp_path, plan.xml, "-Jstress_global=0", f"-Jstress_ep_{i}=20")
    assert rows and {r["label"] for r in rows} == {RETIRADA}
    # the generator says how many users it had inside and how many sessions they started
    assert "MORFEO: en vivo:" in log and "usuarios dentro" in log


def test_jmeter_sessions_follow_the_chain_and_nothing_runs_at_zero(tmp_path):
    plan = live_plan(max_threads=40)
    _, rows, _ = run_jmeter(tmp_path / "a", plan.xml, "-Jstress_global=20")
    assert len({r["label"] for r in rows}) >= 3
    _, rows, _ = run_jmeter(tmp_path / "b", plan.xml, "-Jstress_global=0")
    assert rows == []


def test_jmeter_only_the_users_asked_for_are_inside(tmp_path):
    # 40 threads ready, 3 users asked for: only 3 threads send anything, and the plan writes how many are inside
    plan = live_plan(max_threads=40)
    users_file = tmp_path / "live-users.txt"
    _, rows, _ = run_jmeter(tmp_path / "run", plan.xml, "-Jstress_global=3", f"-Jlive_users_file={users_file}")
    assert rows
    names = {r.get("threadName") for r in rows if r.get("threadName")}
    assert 1 <= len(names) <= 3, names
    assert users_file.read_text(encoding="utf-8").strip() == "3"


def test_a_user_whose_role_changes_ends_its_session_at_once():
    # Focus on the panel: users that were in sessions become dedicated users of one endpoint (or leave). They must not
    # finish a long session of the logs first: after each request they look again at what the panel asks for.
    script = live.GROOVY_LIVE_NEXT_STATE
    assert "props.get('morfeo.control')" in script and "vars.get('morfeo_u')" in script
    assert "vars.put('morfeo_seguir', 'false')" in script.split("Si el panel ha cambiado")[1]
    assert "vars.put('morfeo_u'" in mj.live_arrival_script()


def test_the_think_time_is_cut_when_the_panel_changes_the_user():
    script = mj.live_think_script()
    assert "$" + "{" not in script
    assert "rolCambiado(props, vars, log)" in script and "boolean rolCambiado" in script
    assert "Thread.sleep(Math.min(falta, 500L))" in script and script.rstrip().endswith("}")
    # the script sleeps the think time itself, so it must let go when JMeter stops the thread or the test ends
    assert "!sigueVivo(hilo, ahora)" in script and "hilo.@running" in script and "hilo.getEndTime()" in script


def test_users_reread_the_panel_even_when_all_threads_are_inside():
    # with every thread inside nobody goes through the arrival script: the think time and the next state reread the
    # panel themselves, or Focus would wait for a whole session
    for script in (mj.live_think_script(), mj.live_next_state_script()):
        assert "REFRESCO" not in script and f"> {live.CONTROL_REFRESH_MS}L && cerrojo.tryLock()" in script
        assert "Map leerControl(" in script


def test_jmeter_the_live_test_ends_on_time(tmp_path):
    import time
    plan = live_plan(max_threads=10, live_seconds=4)
    t0 = time.monotonic()
    _, rows, _ = run_jmeter(tmp_path, plan.xml, "-Jstress_global=10")
    assert rows and time.monotonic() - t0 < 4 + 20   # JMeter's start and stop, not a whole think time per user


def test_live_with_requests_does_not_say_there_are_no_clients(tmp_path, capsys):
    # in live mode requests.csv gives the clients per hour; the pool of accounts is seeded by the lab
    import json
    profile, endpoints, out = tmp_path / "p.json", tmp_path / "e.json", tmp_path / "live.jmx"
    profile.write_text(json.dumps(bank_profile()), encoding="utf-8")
    endpoints.write_text(json.dumps(bank_endpoints()), encoding="utf-8")
    csv_path = tmp_path / "requests.csv"
    csv_path.write_text("session_id,client_id,seq,ts_start,ts_end,method,path\n"
                        "s1,a,0,2026-09-23T10:01:00Z,2026-09-23T10:01:01Z,GET,/api/saldo/{id}\n", encoding="utf-8")
    assert jmeter_main([str(profile), str(endpoints), "--mode", "live", "--requests", str(csv_path), "-o", str(out)]) == 0
    assert "no hay clientes identificados" not in capsys.readouterr().err
