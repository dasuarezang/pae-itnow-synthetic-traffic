# Changelog

## 1.7.0

- **Two clusters on two machines** (`topology: split` in `config/lab.yaml`, guide in `docs/TWO-MACHINES.md`): the
  server apart from the load, physically. The cluster of this machine keeps the generators, Grafana, the stress panel
  and the buttons; the application and its database run in a cluster on a server machine, which
  `up --side server --address <IP> --clients-address <IP>` creates there once, published on the network, writing the
  access file `config/server.kubeconfig` to copy to this machine. Then every command runs here as before: `up` also
  installs the Prometheus of the server and starts an image registry (`localhost:5001`) the server nodes pull from;
  `deploy` pushes the application there; the generators send their requests to `http://<address>:7070`; logs, flame
  graphs and the database reset go through the API of the server cluster. The Prometheus of the clients copies the
  series of the server one (federation), so Grafana, the reports and the breaking-point analysis are unchanged.
- **`doctor`** checks the server machine (API, Prometheus, application, clock, registry); **`status`** shows both
  clusters; **`down`** and **`down --side server`** switch each side off; **`resources`** counts only the generators
  and the monitoring against this Docker when the application is on the server machine.
- `topology: single` (the default) is the lab as it was.

### Fixes of the stress mode

- **Requested users in a stress test** (Grafana and the results) are the users set on the control panel, not the
  threads the plan file holds; the console says "users at once set on the stress control panel" instead of
  "1,000 users".
- **Taking over the staircase** (a slider or Focus on the panel) is said in the terminal: the staircase stops there
  and the load stays as set by hand until Stop.
- **The breaking-point report** compares every endpoint with the p95 objective of the application (and says which
  objective it used), not with the break criterion of the staircase, which may be set very high to break only on
  errors. When the generators are the limit, the verdict says which criteria the server met instead of "still
  healthy".
- `stress --max-users` larger than what fits in the generators is said, not cut silently.
- `morfeo jmeter --mode live --requests` no longer warns that there are no identified clients (in live mode the CSV
  gives the clients per hour).

### Safety of the two machines

- The firewall rules `up --side server` prints (and the guide) open the ports only to the other machine (`remoteip`):
  the Kubernetes API, the application, Prometheus and the registry have no password.
- Prometheus no longer accepts `/-/quit` or `/-/reload` from the network (`--web.enable-lifecycle` removed: the lab
  never used it).
- The federated series of the server end when they end there (`track_timestamps_staleness`): a restarted pod of the
  application no longer counts twice for 5 minutes.
- The checks of the server machine never go through a proxy of this machine; `up --side server` refuses a cluster
  created for another address instead of writing an access file that cannot work; `doctor` does not report port 7070
  as busy on the clients machine of a split lab.

After updating, run `up` once: the stress control panel and Prometheus take their new configuration.

## 1.6.1

- **The MORFEO logo** (`deploy/brand/logo.svg`, the project logo redrawn as a vector) on the pages of the lab: the
  row of buttons of both Grafana dashboards, the header of the stress control panel, and the header and the browser
  icon of the results of a run, the history, the comparisons and `breaking-point.html`. It goes inside each page as a
  data URI (`morfeo_lab/brand.py`), so nothing is loaded from the internet and the pages keep it when copied
  elsewhere; `up` mounts it next to the script of the panel. While no test runs, the panel dims everything but its
  header.

## 1.6.0

### Stress tests in users at once

- **The load of `stress` is users at once**, not a multiplier of the traffic. Every thread of a live plan
  (`morfeo jmeter --mode live`) is one user with a fixed number: it is inside when its number is below what the panel
  asks for, and then it is a client with its own account that runs sessions one after another, with the think times of
  the logs; otherwise it waits outside without sending anything. Users that come in arrive within 3 s, not all in the
  same millisecond; users that leave (or change endpoint, with Focus) end their session after the request they are
  in, and stop a think time within half a second. Before, a fixed pool of threads started sessions
  more or less often, so Grafana always showed the same users.
- **Virtual users in Grafana** are the users inside: the plan writes them every 2 s and the exporter of the generator
  publishes them as `morfeo_active_threads`.
- **The panel**: the global slider is the users that follow the sessions of the logs (with how many times the normal
  traffic that is), each endpoint has its dedicated users, and a **Focus** button leaves one endpoint alone. The
  sliders go up to the users the generators can have at once (their threads) instead of growing by themselves; a
  bigger number can still be typed, with a warning.
- **The threads of each generator** come from its memory (about 0.8 MB per user, measured), so the most users at once
  grows with `resources --gen-memory` and with `--generators`. `stress --max-users N` sets a lower top.
- **The automatic staircase climbs in users**: `--start` and `--step` are users (100 and 100 by default). A next step
  with more users than the generators can have stops it before (the generator limit); the "slowing down" cause of the
  old model is gone, because users no longer depend on the answer time. `breaking-point.html` says with how many users
  the server broke.
- **Starting point**: without `--auto`, `stress` starts with the users of the normal traffic of the logs (at least 1).
- **`breaking-point.html` per endpoint**: a table with the p95 of every endpoint at every step and in the last 15 s
  before the break, with the share of its requests above the objective and its server errors, from the requests
  JMeter recorded; the verdict names the first endpoint above the objective and the slowest at the end. The point of
  the project is to know which endpoints give way first, not only when the server does.
- **Collecting the results** no longer loses a generator whose JMeter is still closing its log (GNU tar, "file changed
  as we read it").

## 1.5.3

- **`resources` counts the CPU kind already uses on each node.** The network pod kindnet requests 100m on every
  node, and `resources` shared out all the CPUs of Docker: with 8 CPUs it said that eight generators of 1 CPU fit,
  and one stayed Pending ("Insufficient cpu"). Now it says 7 (and 3 of the default 2 CPUs, not 4), and warns about a
  generator or an application that asks for more than what is left on a node.

## 1.5.2

- **`run` no longer loses a test when it cannot follow it.** With 30,000 users on one machine the process of `run`
  failed with "can't start new thread" while asking the generators how they were, and the results and the report of
  the test were lost. `run` now asks them with one pool of threads for the whole test, retries a poll that cannot
  even start (every 5 s, giving up after 120 s), and when it gives up it stops the test and collects what the
  generators measured: `stop.by` is then `lab_error` (new value in `summary.schema.json`).
- **Grafana "Container memory" of the application** counts each running replica once. For a few minutes after a
  `deploy --restart` or a restart it also added the memory of the old containers, and showed the replicas above their
  limit.

## 1.5.1

- **Grafana "now" figures while a test runs.** The `Live view` and `JMeter view` links that `run` (and `stress`)
  print now end at `now` and refresh every 5 s. They used a fixed range up to the planned end of the test, and Grafana
  evaluates the "now" figures (users, requests/s, mean response time and server errors now) at the end of the range:
  with an end in the future they stayed empty until the last minutes of the test, and always in a test that stopped
  earlier. The link in the results keeps the fixed range of the test.
- **The Windows launcher on its first use** (`morfeo.ps1`): in Windows PowerShell 5.1 it stopped when the tools image
  or the `kind` network did not exist yet, and with Docker closed, instead of building the image, creating the network
  or saying that Docker is not running.

## 1.5.0

### MORFEO with only Docker, and without the internet

- **The MORFEO tools image** (`docker/` at the root of the repository): Python with the libraries of both modules
  (pinned), the Docker client, kind and kubectl. The launchers `morfeo.cmd` (Windows) and `./morfeo` (Linux, macOS)
  run `morfeo …` and `lab …` (this command line) inside it, with the repository mounted and the Docker of the machine:
  Docker is the only thing a machine needs. Results, state and configuration stay in the repository, as before.
- **Inside the image** (`MORFEO_CONTAINER=1`, `morfeo_lab/container.py`) the lab joins the `kind` Docker network and
  reaches the cluster by the names of its nodes: an internal kubeconfig, and Prometheus on its NodePort. The stop page
  of `run` listens on the container, and the launcher publishes it on 127.0.0.1 of the machine only, so Grafana's
  Stop button works as before. Hints show the launcher (`MORFEO_CMD`).
- **`morfeo-lab bundle [--arch amd64,arm64]`** writes `dist/morfeo-offline-<arch>/`: every image MORFEO uses for that
  architecture (gzipped), the code (`morfeo-src.zip`), the JARs of the applications and `LEEME.txt`. `morfeo load
  <folder>` (the launchers) puts the images into the Docker of a machine without the internet; from then on `up`,
  `deploy`, `run` and `stress` find everything there. amd64: Windows and Linux PCs, Intel Macs; arm64: Macs with
  Apple chips (another architecture than this machine's needs the containerd image store).
- **Images reach kind nodes without the internet**: with Docker's containerd image store, `kind load` failed on public
  images ("Could not preload", and the cluster downloaded them itself). The lab now saves and imports only the
  platform of the nodes.
- **The state file uses portable paths** (`targets/bank-api.yaml`, relative to the lab), so an application deployed
  from the machine is found inside the image and the other way round; an older state falls back to the name of the
  application. The JAR is remembered only when it came from `deploy --jar`.

## 1.4.0

### CPU and memory of the lab from the command line

- **`morfeo-lab resources`** shows what the application, its database and each load generator will use (CPU,
  memory, Java heap), where each value comes from (default, `lab.yaml`, the application file or the values set on this
  machine), when it is applied, and whether the lab fits in Docker: how many generators fit in its memory with
  everything at its limit, and the pods that would stay Pending for lack of CPUs.
- With options it changes them, before `up` or between tests: `--app-cpu`, `--app-memory`, `--db-cpu`,
  `--db-memory`, `--gen-cpu`, `--gen-memory`, `--gen-heap`. They go to `config/resources.yaml` (local, not in git),
  applied on top of `lab.yaml` and `targets/*.yaml`, which keep their comments. The application and its database get
  them as both request and limit. Invalid values, or a JMeter heap above 80 % of the memory of a generator, are
  refused and nothing is saved. `--reset` goes back to the YAML files.
- On Windows, `--docker-memory` and `--docker-cpus` set the memory and CPUs of Docker (WSL 2) in `.wslconfig`,
  keeping the rest of the file; they are taken after `wsl --shutdown` and a restart of Docker Desktop.
- `up`, `deploy`, `run` and `stress` say when resources set with `morfeo-lab resources` are in use.

## 1.3.0

### Stress tests: automatic staircase and breaking-point report

- **`morfeo-lab stress <plan> --auto`**: an automatic staircase from `--start` (x of the normal traffic), adding
  `--step` every `--hold` seconds, to all the traffic (the share of the logs) or to one endpoint (`--endpoint`). It
  runs inside the control panel, so it goes on without the terminal; the panel shows the current step, the time to
  the next one and every step so far, and can **pause**, **go back a step** and change the step and the hold live.
  Moving a slider hands the load over to the person.
- The first step starts with the **first requests that arrive**, and a step only counts the seconds with figures:
  while the generators start, or if Prometheus does not answer, the staircase waits instead of climbing blind.
- **Breaking point**: more than `--max-error-pct` % server errors (5), a p95 above `--max-p95-ms` (the p95
  objective of the application), or no answer at all while the generators are sending, for 10 s in a row. Before
  each step the autopilot checks that the users it needs at once (Little's law: the sessions of the logs, their think
  time plus the measured answer time of their requests) fit in 90 % of the threads of the generators: if not, it
  stops there and says the **generators are the limit**, not the server. A first step that already does not fit is
  refused. Either way the lab stops the test by itself, and keeps asking until the scenario takes the stop.
- **Breaking-point report** (`breaking-point.html` and `.json` in the scenario folder, and a summary in the
  terminal): where it broke and at how much traffic, the last healthy step, every step with what was asked for and
  what arrived, and **what saturated first** (CPU, memory, JVM heap and GC, Tomcat threads, HikariCP, the database,
  the generators), in order and with the step that was running then.
- Grafana marks every step and the end of the staircase on the charts.

### Stress tests with the load set live (first part)

- **`morfeo-lab stress <plan>`**, a mode next to `run`: the load is set while the test runs, on a **control panel**
  with sliders (`http://localhost:7073`, a **Stress control** button next to Stop and KILL in both Grafana views). It
  is served from inside the cluster, like the emergency button, and only this machine reaches it.
- The plan is a plan of `morfeo jmeter --mode live` (morfeo-python). **x1 is the normal traffic of the logs**: the
  mean sessions per hour of the hours with activity, with the clients per hour of the logs. Nothing is fixed for an
  application: the endpoints, their share, the pauses and the number of clients come from the logs.
- **Global slider**: sessions that follow the Markov chain of the logs, so every endpoint keeps the share of the
  logs at any load; x10 is ten times the normal traffic, with ten times the clients. **One slider per endpoint**:
  users that only call that endpoint, at the pace of the logs, on top of the sessions. `--endpoint 'POST /api/x'`
  starts with only that endpoint. Logarithmic sliders with a box for any value: there is no upper limit.
- The panel shows, per endpoint and live: normal, requested and actual req/s, p95, server errors and 4xx; the users
  requested and actual; the active accounts; and a warning when the generators, not the server, set the limit.
- **Accounts**: before the test the lab adds them to the database with the new `dependencies.postgres.stress_seed_sql`
  of the application (a pool sized from the clients of the logs, and accounts with balance to spare for the users
  that only call one endpoint). bank-api has one.
- The automatic stop is off by default in `stress` (the point is to push the server; `--autostop` turns it on); Stop
  and KILL work as always. The moves of the sliders go with the results (`stress.json`) and are drawn in the JMeter
  view (*Stress control: multipliers*).
- **Recreate the lab** to publish the panel's port on an existing kind cluster (`down --destroy`, then `up`).
- Every plan of morfeo jmeter now draws its sessions and new-user ids per generator (`morfeo_generator` in the
  seed): with several generators they no longer repeat each other, and new users created in a session get a `_g<n>`
  suffix. Runs of the same plan are therefore not identical to runs before 1.3.0.
- On clusters other than kind, open the panel through `morfeo-lab dashboard` (localhost): the panel only accepts
  slider moves addressed to this machine.

## 1.2.0

### Emergency button: kill JMeter at once

- A second button in Grafana, **KILL JMETER**, next to **Stop the test** at the top of both views and impossible to
  confuse with it: Stop is amber and graceful (the requests in progress finish, the results are kept); KILL is red
  with a yellow hazard border, and **one click** kills the load generators at once. The load stops within about 2 s
  and the results of that test are lost (they live inside the generator pods).
- It is served from **inside the cluster** (`killswitch` in the monitoring namespace, on
  `http://localhost:7072/kill`), so it works even when the terminal that runs the test is gone or stuck. It may only
  list and delete the generators (a Role in their namespace). The link at the top of the dashboards opens its page,
  which says what is running and asks once. The kill on one click is only done for the Grafana page (same site) or
  an address typed by hand: another website or a browser prefetch gets the page that asks first, and kind publishes
  the port on 127.0.0.1 only.
- `morfeo-lab kill` does the same from a terminal, with kubectl.
- Killing: a `morfeo-kill` ConfigMap records who and when; the generator Jobs are deleted leaving their pods (no new
  pod is started) and every generator pod is deleted with a grace period of 0 (the kubelet stops JMeter within about
  2 s).
- The `run` that followed the test reports the kill at once (not as a crashed generator), whether it happened
  under load, while the generators were starting or while the results were being collected; it records the scenario
  as an error and skips the scenarios left, so the load never comes back. Grafana marks the kill on every chart in red; the stop mark is now yellow.
- **Recreate the lab** to get the button on an existing kind cluster (`down --destroy`, then `up`): kind publishes
  ports only when the cluster is created. `up` says so; `morfeo-lab kill` works meanwhile.

## 1.1.0

### Stopping a test and seeing where the server failed

- A running test can be stopped from any terminal (`morfeo-lab stop`) and from Grafana (a **Stop the test** button
  that opens the stop page `run` serves on `http://localhost:7071/stop`), besides `Ctrl+C`. The partial results are
  always kept and analysed.
- **Automatic stop**: a test stops by itself when more than 1 % of the requests of the last 10 s are server errors,
  and at least 3 of them (`autostop` in `config/lab.yaml`; `run --no-autostop` turns it off for one run).
- Grafana marks the first server error (endpoint and code) and the stop (who and why) on every chart.
- The report, the terminal and `summary.json` (`stop`, `failure`) say who stopped the test and why, the first server
  error with the client and session that got it and the session's earlier requests, every endpoint with server
  errors, and the application's log from 10 s before the first error to the stop
  (`app/around-first-error.log`).
- If a generator does not get the stop request (a `kubectl exec` that fails), it is sent again; if a generator still
  does not stop within 180 s, what it wrote so far is collected anyway instead of losing the results.
- The lab time limit (`generators.max_duration`) ends only its scenario, as in 1.0.0 (it is not counted as an
  interruption); only a stop by hand skips the scenarios left.

### Two Grafana views: Server and JMeter

- **Server** (`MORFEO · Server`, the dashboard of 1.0.0, same address): how the application answers and what it
  spends, now also Tomcat threads, database connections (HikariCP), JVM heap and database transactions.
- **JMeter** (`MORFEO · JMeter (injected load)`, new): the load being injected right now: virtual users and requests
  per second, requested and actual; what is sent to each endpoint; the setUp apart from the load; connection and
  first-byte times; and each load generator.
- Links at the top of both switch views keeping the run, scenario, endpoint and time range; both have the **Stop the
  test** button. `run` prints both links (`Live view` and `JMeter view`).

## 1.0.0

First release of the MORFEO lab.

### What it does

- Runs JMeter test plans (`.jmx`) written by the MORFEO AI engine against a Java application on Kubernetes, **exactly
  as written**: the lab adds no load and no requests of its own.
- Works with any Java application that is an executable JAR or a ready image, with PostgreSQL as its only dependency:
  one YAML file per application (`targets/`).
- Creates its own multi-node kind cluster (separate nodes for the application and the load generators) or uses any
  cluster `kubectl` can reach.
- Measures both sides: every sample from JMeter, server metrics from Prometheus (CPU and throttling, memory, heap, GC,
  web threads, database pool, database CPU and connections, restarts) and the traffic log of the application.
- Judges each scenario against the acceptance criteria of the application, explains where the application saturates
  and, for plans with several load levels, reports the capacity.

### Plans

- Standard thread groups (with setUp and tearDown), Concurrency, Arrivals, Free-Form Arrivals, Ultimate and Stepping
  Thread Groups, Open Model Thread Group, and Constant, Precise and Throughput Shaping timers.
- Plans are sent unchanged unless the cluster requires otherwise: requests to localhost go to the deployed
  application, listeners are removed, data files are made relative.
- Plans that can be divided run on several generators with the total load preserved exactly; plans that pace
  themselves with a script run on one generator; plans that divide their own load read `morfeo_generators` and
  `morfeo_generator`.
- Plugins missing from the generator image are reported with the line to add.

### Results

- A page per run with the verdict and its reason first, diagnosis, acceptance criteria, capacity, charts,
  endpoints and errors; a history page; a comparison page; the official JMeter report; a flame graph.
- `summary.json` (schema version 1, JSON Schema included) and the application's merged traffic log, for the AI engine.
- `junit.xml`, `endpoints.csv` and `timeseries.csv` for CI.
- Warm-up is excluded from the headline figures; setUp and tearDown are reported apart; requested and actual load are
  compared; saturated generators are reported.

### Operation

- Commands: `doctor`, `up`, `status`, `dashboard`, `down`, `deploy`, `validate` (with `--json` for CI, no cluster
  needed), `run`, `open`, `report`, `compare`.
- `Ctrl+C` stops a test cleanly and keeps the partial results; every wait has a time limit.
- The database is restored before every scenario; `--fresh` restarts the JVM for a cold start; `--baseline` fails a
  scenario that got worse than an earlier run.
- JMeter, its plugins and the Kubernetes node image are pinned; the generator image build verifies checksums and runs a
  plan with every kind of thread group.
- Works in PowerShell, the classic Windows console and terminals without colour.
