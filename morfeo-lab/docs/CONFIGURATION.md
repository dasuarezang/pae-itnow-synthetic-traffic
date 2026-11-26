# Lab configuration (`config/lab.yaml`)

Where and how the tests run. Plans and application files never refer to it. Every option has a default (the shipped
file only restates them with comments), so a file can contain just the options you change. Another file:
`morfeo-lab --config other.yaml …` or the `MORFEO_LAB_CONFIG` variable. A misspelt option is reported with a suggestion.

## `cluster`

| Option | Default | |
|---|---|---|
| `provider` | `kind` | `kind`: the lab creates and owns a multi-node kind cluster. `existing`: any cluster `kubectl` can reach (Docker Desktop Kubernetes, minikube, k3s, a company cluster). |
| `name` | `morfeo` | Name of the kind cluster. |
| `context` | – | `kubectl` context (default `kind-<name>`, or the current one with `existing`). |
| `node_image` | `kindest/node:v1.31.2` | Pinned, so every machine runs the same Kubernetes. |
| `pools` | `true` | Keep the application and the generators on different nodes. With `existing`, label your nodes (`up` prints the commands) or set `false` on a single-node cluster (fine for functional tests, not for measuring capacity). |
| `nodes.app`, `nodes.generators` | `1`, `1` | Nodes per pool in a kind cluster. |
| `image_loader` | `auto` | How images built on this machine reach the cluster: `auto`, `kind`, `docker` (Docker Desktop), `minikube`, `k3s`, `registry`. |
| `registry` | – | Required with `image_loader: registry` (for example `localhost:5001`). |
| `ports` | grafana 3000, prometheus 9090, app 7070, stop 7071 | Ports on `localhost` published by kind; `stop` is the stop page `run` serves while a test runs. |

## `topology` and `split`

`topology: single` (default) runs everything in the cluster above. `topology: split` runs the application and its
database in a second kind cluster on a server machine: [TWO-MACHINES.md](TWO-MACHINES.md).

| Option | Default | |
|---|---|---|
| `split.server.address` | – | IP of the server machine as this machine reaches it; `host.docker.internal` tries both clusters on one machine. |
| `split.server.kubeconfig` | `config/server.kubeconfig` | The access file `up --side server` writes on the server machine, copied here. |
| `split.server.name` | `morfeo-server` | Name of the server kind cluster (different from `cluster.name`). |
| `split.server.ports` | api 6443, app 7070, prometheus 9090 | Ports the server machine publishes on its network: open them in its firewall. |
| `split.registry.port` | `5001` | Port of the image registry on this machine, which the server nodes pull from. |

## `namespaces`
`app`, `generators`, `monitoring` (defaults `morfeo-app`, `morfeo-generators`, `morfeo-monitoring`).

## `generators`

| Option | Default | |
|---|---|---|
| `jmeter_plugins` | casutg, tst, functions, dummy | Plugin ids installed in the generator image. `up` rebuilds the image when the list changes. Versions and checksums: `images/generator/plugins.json`. |
| `cpu`, `memory` | `2`, `2Gi` | Resources of **each** generator. |
| `jvm_heap` | `1g` | Heap of JMeter. |
| `max_threads_per_generator` | `1000` | With `--generators auto`, a generator is never asked for more than this. |
| `max_rps_per_generator` | `2500` | Same, in requests (or arrivals) per second. |
| `max_generators` | `8` | Upper limit of generators. |
| `max_duration` | `2h` | No scenario may be planned for, or run, longer than this. |
| `start_timeout` | `300` | Seconds to wait for every generator to be ready. |

## `monitoring`

| Option | Default | |
|---|---|---|
| `enabled` | `true` | Prometheus (server metrics). With `false` the run still works, without server metrics. |
| `grafana` | `true` | Grafana with the live dashboard. |
| `grafana_url` | – | Address used in result links (default `http://localhost:<ports.grafana>`). |
| `prometheus_image`, `grafana_image`, `postgres_exporter_image` | pinned | Third-party images. |
| `postgres_exporter` | `true` | PostgreSQL metrics, in its own pod: if its image cannot be pulled, the application and the database are unaffected. |
| `scrape_interval` | `5s` | |
| `persistent`, `storage`, `retention`, `retention_size` | `true`, `10Gi`, `30d`, `8GB` | History kept by Prometheus (needs a default StorageClass). |
| `profiling` | `enabled: true`, `event: cpu`, `interval: 20ms`, `chunk: 10s` | Flame graph (`event`: cpu, wall, alloc or lock). |

## `autostop`
Stops a test by itself when the server fails. `enabled` (true); `window` (10s); `server_error_pct` (1): the share of
server errors (5xx, no response, failed assertion) in the window above which it stops; `min_errors` (3): with few
requests per second a single 503 is already more than 1 %, so at least this many are needed. `run --no-autostop` turns
it off for one run (to look for the saturation point, where 503s are expected).

## `regression`
`latency_pct` (15) and `error_rate_pp` (0.5): how much worse than the baseline (`run --baseline`) a scenario may be.

## `results`
`dir` (default `results`): where runs are written.

## Resources set on this machine (`config/resources.yaml`)

`morfeo-lab resources` writes this file, next to the lab configuration, and the lab applies it on top of `lab.yaml`
and `targets/<application>.yaml`. Those files keep their comments and stay as they are in git; this one is local
(`.gitignore`). It can also be written by hand:

```yaml
generators: { cpu: "4", memory: 4Gi, jvm_heap: 3g }      # each load generator
applications:
  bank-api:
    app:      { cpu: "2", memory: 2Gi }                   # the application (request = limit)
    database: { cpu: "1", memory: 1Gi }                   # its PostgreSQL (request = limit)
```

CPU and memory of the application and the database are set as both request and limit, so the pod gets exactly that
whatever else runs on the machine. `jvm_heap` must be at most 80 % of the memory of a generator. The application
takes the values at the next `deploy`; the generators at the next `run` or `stress`. `up`, `deploy`, `run` and
`stress` say when the file is in use; `morfeo-lab resources --reset` goes back to the YAML files.

## Environment variables

| Variable | |
|---|---|
| `MORFEO_LAB_CONFIG` | Another lab configuration file. |
| `MORFEO_BUILD_CA` | Path to a PEM file with the certificate authority of a network that inspects HTTPS. It is passed to the image builds as a build secret (never stored in an image). |
| `MORFEO_VERBOSE` | Same as `-v`. |
| `NO_COLOR` | Disables colours. |
