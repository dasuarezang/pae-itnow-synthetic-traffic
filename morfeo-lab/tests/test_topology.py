"""Two clusters on two machines (topology: split): the generators here, the application on a server machine."""
from __future__ import annotations

import copy
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from morfeo_lab import cli, cluster, config, kube, resources, topology, validate
from morfeo_lab.config import load_target
from morfeo_lab.errors import LabError
from morfeo_lab.images import Images

LAB = config.load_lab()


def split_lab(**server) -> dict:
    lab = copy.deepcopy(LAB)
    lab["topology"] = "split"
    lab["split"]["server"].update({"address": "192.168.1.50", **server})
    return lab


def documents(text: str) -> list[dict]:
    return [d for d in yaml.safe_load_all(text) if d]


class Configuration(unittest.TestCase):
    def errors(self, cfg: dict) -> list[str]:
        return config.split_errors(config.deep_merge(config.LAB_DEFAULTS, cfg))

    def test_one_cluster_is_the_default(self):
        self.assertEqual(LAB["topology"], "single")
        self.assertFalse(topology.split(LAB))
        self.assertEqual(self.errors({}), [])

    def test_a_split_lab_is_checked(self):
        self.assertEqual(self.errors({"topology": "split"}), [])
        self.assertIn("topology must be one of", self.errors({"topology": "two"})[0])
        self.assertTrue(any("provider: kind" in e for e in
                            self.errors({"topology": "split", "cluster": {"provider": "existing"}})))
        self.assertTrue(any("must differ" in e for e in
                            self.errors({"topology": "split", "split": {"server": {"name": "morfeo"}}})))
        self.assertTrue(any("port number" in e for e in
                            self.errors({"split": {"server": {"ports": {"app": 70000}}}})))

    def test_the_address_of_the_server_is_required_when_it_is_used(self):
        lab = split_lab(address=None)
        with self.assertRaises(LabError) as e:
            topology.address(lab)
        self.assertIn("split.server.address", str(e.exception))


class Addresses(unittest.TestCase):
    def test_the_generators_reach_the_service_or_the_server_machine(self):
        self.assertEqual(topology.app_url(LAB, "http", 8080), "http://app.morfeo-app.svc.cluster.local:8080")
        self.assertEqual(topology.app_url(split_lab(), "http", 8080), "http://192.168.1.50:7070")
        t = load_target("bank-api", check_files=False)
        self.assertEqual(topology.target_url(split_lab(ports={"api": 6443, "app": 8000, "prometheus": 9090}), t),
                         "http://192.168.1.50:8000")
        self.assertEqual(topology.federation_target(split_lab()), "192.168.1.50:9090")

    def test_validate_uses_the_same_address(self):
        t = load_target("bank-api", check_files=False)
        self.assertEqual(validate._app_url(split_lab(), t, 8080), "http://192.168.1.50:7070")
        self.assertEqual(validate._app_url(LAB, t, 8080), t.url("morfeo-app"))
        # a split lab without an address yet still validates plans
        self.assertEqual(validate._app_url(split_lab(address=None), None, 8080),
                         "http://app.morfeo-app.svc.cluster.local:8080")


class Clusters(unittest.TestCase):
    def test_one_cluster_is_both_sides(self):
        server, clients = kube.kubes(LAB)
        self.assertIs(server, clients)
        self.assertEqual(kube.Kube(LAB, topology.SERVER).side, topology.CLIENTS)

    def test_the_server_cluster_is_reached_with_its_access_file(self):
        lab = split_lab()
        server, clients = kube.kubes(lab)
        self.assertEqual((server.side, server.provider, server.cluster), ("server", "remote", "morfeo-server"))
        cmd = server.k("get", "pods")
        self.assertEqual(cmd[:5], ["kubectl", "--kubeconfig", str(topology.kubeconfig_path(lab)), "--context",
                                   "kind-morfeo-server"])
        self.assertNotIn("--kubeconfig", clients.k("get", "pods"))
        self.assertEqual(clients.cluster, LAB["cluster"]["name"])

    def test_without_the_access_file_it_says_how_to_get_it(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        server = kube.Kube(split_lab(kubeconfig=str(tmp / "missing.kubeconfig")), topology.SERVER)
        self.assertFalse(server.cluster_exists())
        with self.assertRaises(LabError) as e:
            server.require_cluster()
        self.assertIn("up --side server", str(e.exception))

    def test_on_the_server_machine_it_is_a_local_kind_cluster(self):
        server = kube.Kube(split_lab(), topology.SERVER, local_server=True)
        self.assertEqual((server.provider, server.kubeconfig), ("kind", None))


class Manifests(unittest.TestCase):
    def test_the_clients_cluster_has_no_application_nodes_or_port(self):
        c = LAB["cluster"]
        doc = documents(kube.render("kind/cluster.yaml.j2", cluster=c, split=True))[0]
        pools = [n.get("labels", {}).get("morfeo.io/pool") for n in doc["nodes"]]
        self.assertNotIn("app", pools)
        self.assertIn("generators", pools)
        ports = [m["containerPort"] for m in doc["nodes"][0]["extraPortMappings"]]
        self.assertNotIn(30070, ports)
        single = documents(kube.render("kind/cluster.yaml.j2", cluster=c, split=False))[0]
        self.assertIn("app", [n.get("labels", {}).get("morfeo.io/pool") for n in single["nodes"]])

    def test_the_server_cluster_is_published_to_the_network(self):
        doc = documents(kube.render("kind/server.yaml.j2", name="morfeo-server", node_image="kindest/node:v1.31.2",
                                    ports={"api": 6443, "app": 7070, "prometheus": 9090},
                                    sans=["192.168.1.50", "host.docker.internal"], app_nodes=1))[0]
        self.assertEqual(doc["networking"], {"apiServerAddress": "0.0.0.0", "apiServerPort": 6443})
        self.assertIn('"192.168.1.50"', doc["kubeadmConfigPatches"][0])
        self.assertIn("config_path", doc["containerdConfigPatches"][0])
        maps = {m["containerPort"]: m for m in doc["nodes"][0]["extraPortMappings"]}
        self.assertEqual((maps[30070]["hostPort"], maps[30090]["hostPort"]), (7070, 9090))
        self.assertTrue(all("listenAddress" not in m for m in maps.values()))   # every interface
        self.assertEqual([n["labels"]["morfeo.io/pool"] for n in doc["nodes"]], ["system", "app"])

    def stack(self, lab: dict, side: str) -> list[dict]:
        k = kube.Kube(lab, topology.SERVER if side == "server" else topology.CLIENTS)
        return documents(cluster.monitoring_manifest(lab, k, side, persistent=False))

    def prometheus(self, docs: list[dict]) -> dict:
        cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "prometheus-config")
        return yaml.safe_load(cm["data"]["prometheus.yml"])

    def test_the_server_prometheus_labels_its_series_and_has_no_grafana(self):
        docs = self.stack(split_lab(), "server")
        self.assertFalse(any(d["metadata"]["name"] == "grafana" for d in docs))
        prom = self.prometheus(docs)
        self.assertEqual(prom["global"]["external_labels"], {"morfeo_cluster": "server"})
        pods = next(j for j in prom["scrape_configs"] if j["job_name"] == "morfeo-pods")
        self.assertEqual(pods["kubernetes_sd_configs"][0]["namespaces"]["names"], ["morfeo-app", "morfeo-monitoring"])

    def test_the_clients_prometheus_copies_the_server_one(self):
        docs = self.stack(split_lab(), "clients")
        self.assertTrue(any(d["metadata"]["name"] == "grafana" for d in docs))
        prom = self.prometheus(docs)
        fed = next(j for j in prom["scrape_configs"] if j["job_name"] == "morfeo-server")
        self.assertEqual(fed["metrics_path"], "/federate")
        self.assertTrue(fed["honor_labels"])
        self.assertEqual(fed["static_configs"][0]["targets"], ["192.168.1.50:9090"])
        self.assertIn("ALERTS", fed["params"]["match[]"][0])   # the alerts are evaluated again, not copied
        # a series that ends on the server (a restarted pod) must end here too, not linger for the 5 min lookback
        self.assertTrue(fed["track_timestamps_staleness"])

    def test_no_prometheus_can_be_shut_down_through_the_network(self):
        for lab, side in ((split_lab(), "server"), (split_lab(), "clients"), (LAB, "all")):
            text = " ".join(str(d) for d in self.stack(lab, side))
            self.assertNotIn("enable-lifecycle", text)

    def test_one_cluster_keeps_one_prometheus_for_everything(self):
        prom = self.prometheus(self.stack(LAB, "all"))
        self.assertNotIn("external_labels", prom["global"])
        self.assertFalse(any(j["job_name"] == "morfeo-server" for j in prom["scrape_configs"]))
        pods = next(j for j in prom["scrape_configs"] if j["job_name"] == "morfeo-pods")
        self.assertEqual(len(pods["kubernetes_sd_configs"][0]["namespaces"]["names"]), 3)


class ServerMachine(unittest.TestCase):
    def test_the_access_file_points_at_the_server_machine(self):
        raw = ("apiVersion: v1\nclusters:\n- cluster:\n    certificate-authority-data: X\n"
               "    server: https://0.0.0.0:6443\n  name: kind-morfeo-server\n")
        fixed = topology.external_kubeconfig(raw, "192.168.1.50", 6443)
        self.assertIn("server: https://192.168.1.50:6443", fixed)
        self.assertNotIn("0.0.0.0", fixed)
        with self.assertRaises(LabError):
            topology.external_kubeconfig("apiVersion: v1\n", "x", 1)

    def test_the_server_pulls_the_images_from_the_clients_machine(self):
        toml = topology.mirror_hosts_toml(split_lab(), "192.168.1.20")
        self.assertIn('server = "http://192.168.1.20:5001"', toml)
        self.assertIn('[host."http://192.168.1.20:5001"]', toml)

    def test_the_firewall_line(self):
        self.assertEqual(topology.firewall_command([6443, 7070], "MORFEO server"),
                         'netsh advfirewall firewall add rule name="MORFEO server" dir=in action=allow protocol=TCP '
                         'localport=6443,7070')
        # only the other machine may reach the ports: they have no password
        self.assertTrue(topology.firewall_command([5001], "r", "192.168.1.50").endswith("localport=5001 remoteip=192.168.1.50"))
        self.assertNotIn("remoteip", topology.firewall_command([5001], "r", topology.SAME_MACHINE))

    def test_the_server_machine_is_never_reached_through_a_proxy(self):
        import urllib.request
        handlers = [h for h in topology._OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)]
        self.assertTrue(all(not h.proxies for h in handlers))   # an empty ProxyHandler replaces the default one

    def test_the_application_things_of_a_run_go_to_the_server_cluster(self):
        # with one cluster both are the same object, so only the code says which one each call uses
        src = (Path(cluster.__file__).parent / "run" / "execute.py").read_text(encoding="utf-8")
        for call in ("ensure_replicas(app_kube", "app_pods(app_kube", "log_offsets(app_kube", "profiling.clear(app_kube",
                     "save_replica_logs(app_kube", "collect_profile(app_kube", "app_url=topology.target_url(lab, t)"):
            self.assertIn(call, src)

    def test_up_takes_the_side_and_the_addresses(self):
        args = cli.build_parser().parse_args(["up", "--side", "server", "--address", "10.0.0.2",
                                              "--clients-address", "10.0.0.3"])
        self.assertEqual((args.side, args.address, args.clients_address), ("server", "10.0.0.2", "10.0.0.3"))
        self.assertIsNone(cli.build_parser().parse_args(["up"]).side)
        self.assertEqual(cli.build_parser().parse_args(["down", "--side", "server", "--destroy"]).side, "server")

    def test_up_server_needs_a_split_lab_and_the_addresses(self):
        with self.assertRaises(LabError):
            cluster.up_server(LAB, "10.0.0.2", "10.0.0.3")


class Images_(unittest.TestCase):
    def test_images_for_the_server_go_through_the_registry(self):
        lab = split_lab()
        server, clients = kube.kubes(lab)
        images = Images(lab, server)
        self.assertEqual(images.loader, "registry")
        self.assertEqual(images.ref("morfeo/app-bank-api:abc"), "localhost:5001/morfeo/app-bank-api:abc")
        self.assertFalse(Images(lab, clients).remote)

    def test_each_cluster_gets_its_own_lab_images(self):
        lab = split_lab()
        server, clients = kube.kubes(lab)
        seen = {}

        class Fake(Images):
            def ensure(self, image, build_fn, name=None):
                seen.setdefault(self.kube.side, []).append(image.split(":")[0])
                return False

            def exists_locally(self, image):
                return True

        cluster.ensure_lab_images(Fake(lab, server), lab, quiet=True)
        cluster.ensure_lab_images(Fake(lab, clients), lab, quiet=True)
        self.assertEqual(seen, {"server": ["morfeo/app-agents"], "clients": ["morfeo/generator"]})


class Resources(unittest.TestCase):
    def test_the_application_does_not_count_against_this_docker(self):
        t = load_target("bank-api", check_files=False)
        single = resources.capacity(LAB, t, 8 * 2**30, 4)
        split = resources.capacity(split_lab(), t, 8 * 2**30, 4)
        rooms = [int(n.split("room for ")[1].split()[0]) for n in (single[0], split[0])]
        self.assertGreater(rooms[1], rooms[0])
        self.assertTrue(any("server machine" in n for n in split))


if __name__ == "__main__":
    unittest.main()
