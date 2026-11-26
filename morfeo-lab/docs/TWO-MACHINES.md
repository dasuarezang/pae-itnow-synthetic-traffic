# Two machines: the server apart from the load (`topology: split`)

With one cluster the application and the load generators are on different nodes, but kind nodes are containers of the
same Docker: they share the CPU and the memory of one machine. When the server must be **physically** apart from the
clients, the lab runs two clusters on two machines:

```
CLIENTS MACHINE (runs the commands)          SERVER MACHINE
kind cluster "morfeo"                        kind cluster "morfeo-server"
  morfeo-generators  JMeter  ── HTTP ─────►    morfeo-app         the application, PostgreSQL
  morfeo-monitoring  Prometheus ◄─ federation ─ morfeo-monitoring  Prometheus (its own history)
                     Grafana, stress panel, KILL
  image registry :5001  ◄──── pulls the images ── containerd of the server nodes
  morfeo-lab  ─────── Kubernetes API :6443 ─────►
```

- The generators send their requests to `http://<server address>:7070` (a NodePort of the application).
- `morfeo-lab` drives the server cluster through its API (`:6443`) with an access file the server machine writes.
- The Prometheus of the clients copies every series of the Prometheus of the server (federation, every scrape
  interval). Grafana, the reports and `breaking-point.html` read one Prometheus as before; the server keeps its own
  history too, labelled `morfeo_cluster="server"`.
- Images built on the clients machine (the application, its agents) are pushed to a registry there
  (`localhost:5001`); the server nodes pull them from `http://<clients address>:5001`.

Everything else (plans, `run`, `stress`, the panel, the buttons, the results) works as with one cluster.

## What you need

- Two machines with Docker Desktop (Windows) or Docker (Linux), the lab and its launcher (`morfeo.cmd` / `morfeo`).
- Both on the same network, each reaching the other by IP. A cable or a quiet network is better than a busy Wi-Fi:
  the network is now part of what is measured (its latency adds to every request).
- Administrator rights on the server machine to open its firewall (and on the clients machine for port 5001).
- The clocks of both machines in sync (Windows: Settings > Time > Sync now). `doctor` and `up` say how far apart
  they are: the reports line up the metrics of the server with the requests of JMeter by time.
- Internet on the server machine the first time: it downloads the images of PostgreSQL, Prometheus and the database
  exporter itself (the application and its agents come from the clients machine).
- A lab that ran with one cluster on the clients machine: delete it first (`down --destroy`). Its cluster has
  application nodes and the port 7070, which the split lab does not use.

## 1. On the server machine

Find its IP (`ipconfig` on Windows: IPv4 Address of the Wi-Fi or Ethernet adapter) and the IP of the clients machine.
In `config/lab.yaml` set `topology: split`, then:

```powershell
.\morfeo.cmd lab up --side server --address 192.168.1.50 --clients-address 192.168.1.20
```

It creates the kind cluster `morfeo-server` (one system node and `cluster.nodes.app` application nodes) with its API,
the application port and Prometheus published on the network, tells its nodes where the registry of the clients is,
and writes `config/server.kubeconfig`. Then, as it prints:

1. Open the ports in its firewall (PowerShell as administrator):
   ```powershell
   netsh advfirewall firewall add rule name="MORFEO server" dir=in action=allow protocol=TCP localport=6443,7070,9090 remoteip=192.168.1.20
   ```
2. Copy `config/server.kubeconfig` to the `config` folder of the lab on the clients machine. It is the key to that
   cluster: keep it out of git (it is in `.gitignore`) and out of public places.

The server machine does nothing else: it can stay without a screen during the tests. Its CPU and memory for Docker
are set there (`resources --docker-memory/--docker-cpus`, then restart Docker Desktop).

## 2. On the clients machine

In `config/lab.yaml`:

```yaml
topology: split
split:
  server:
    address: 192.168.1.50
```

Open port 5001 (the registry) in its firewall:

```powershell
netsh advfirewall firewall add rule name="MORFEO registry" dir=in action=allow protocol=TCP localport=5001 remoteip=192.168.1.50
```

Then as always:

```powershell
.\morfeo.cmd lab doctor            # "Server machine": API, Prometheus, application, clock, registry
.\morfeo.cmd lab up                # the clients cluster, the registry, the images, the monitoring of both
.\morfeo.cmd lab deploy bank-api   # builds here, pushes to the registry, deploys on the server machine
.\morfeo.cmd lab stress morfeo-lab/scenarios/estres-vivo.jmx --auto --generators 1
```

The live plan `morfeo-lab/scenarios/estres-vivo.jmx` is made with `morfeo jmeter --mode live` (TUTORIAL.md, stress section).
`remoteip` keeps each rule to the other machine: the Kubernetes API, the application, Prometheus and the registry have
no password, so nobody else on the network should reach them.

`status` shows both clusters. `resources --app-* --db-*` are set here and applied by `deploy` on the server; the
fit check of `resources` counts only the generators and the monitoring against this Docker.

## Trying it on one machine

`address: host.docker.internal` puts both clusters on one machine and makes every connection go through the ports of
the machine, as with two. The Prometheus of the clients needs another port then (`cluster.ports.prometheus: 9091`):

```powershell
.\morfeo.cmd lab up --side server --address host.docker.internal
.\morfeo.cmd lab up
```

The load and the server share the CPU again, so this is for trying the setup, not for measuring.

## Switching off

| Where | Command | What it does |
|---|---|---|
| clients | `lab down` | removes the application (on the server) and the generators |
| clients | `lab down --destroy` | deletes the clients cluster and the registry |
| server | `lab down --side server --destroy` | deletes the server cluster and its access file |

A server cluster is created for one address: when the IP of the server machine changes, recreate it
(`down --side server --destroy`, then `up --side server`) and copy the new access file.

## When something fails

| Symptom | Likely cause |
|---|---|
| `Cannot reach the server cluster at …:6443` | server machine off, its lab not up, another network, or port 6443 closed in its firewall |
| `The Prometheus of the server does not answer` | port 9090 closed in the firewall of the server machine |
| the application stays in `ImagePullBackOff` | port 5001 closed on the clients machine, or a wrong `--clients-address` |
| `x509: certificate is valid for …, not …` | the server cluster was created for another address: recreate it |
| connection errors in the results, 0 % server CPU | the generators cannot reach port 7070 of the server machine |
