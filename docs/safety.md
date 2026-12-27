# Safety model

What is guaranteed, how, and — just as importantly — what is not.

## The core claim

**Nothing is writing while we copy.** Everything else rests on this. If it is
false, byte-exact verification is worthless: we would have faithfully verified a
torn snapshot.

That is why the tool is *application-unaware*. We never ask "is this Postgres?"
We ask "is this container stopped?" Once it is, a volume is just bytes, and a
ClickHouse, a Redis and a service nobody has ever heard of are the same problem.

## Why we do not trust Coolify's stop endpoint

Three verified upstream behaviours make "call stop and proceed" unsafe:

1. **Every stop is asynchronous.** `action_stop` is a `dispatch(...)`; the HTTP
   call returns before anything has stopped.
2. **Applications: previews are not stopped.**
   `StopApplication::dispatch($application, false, ...)` — the second argument is
   `$previewDeployments`, and the API always passes `false`. Preview containers
   keep running and **keep writing**.
3. **Services: containers are found from DB records, not labels.** `StopService`
   stops names built from the parsed model, so a compose container Coolify never
   parsed is never stopped.

So we poll the daemon: `docker ps -a --filter label=coolify.*Id={id}`, and require
**every** container — previews included — to be `exited`.

Note the `-a`. Geczy's script uses bare `docker ps`, which is exactly why a
stopped container's volume gets silently skipped there.

## Why we check that the label filter can still see the stack

The gates above all rest on one query: `docker ps -a --filter label=coolify.*`.
If that query is wrong, it does not fail — **it returns an empty list**, and an
empty list is indistinguishable from a quiesced stack.

Coolify writes `coolify.projectName` / `coolify.environmentName` /
`coolify.resourceName` into the compose it generates **at deploy time**, and does
not re-write them when you rename a project. Rename one, and every container
still running from before the rename keeps advertising the old slug. We AND all
three labels, so a single stale field hides the whole stack from every gate at
once — the stop gate reports quiesced, the mount capture finds nothing, and the
mid-copy restart check watches an empty set while a live process writes.

The consequences are not symmetric, which is why the check is unconditional:

- Data in a **declared, named volume** still trips QUIESCE's "volumes but no
  containers" guard. Survivable — a refusal and a rollback.
- Data in a **bind mount or an anonymous volume** appears in no Coolify API, so
  the manifest is empty, that guard never fires, Coolify stops the source from
  its own DB rows regardless of labels, and the target starts empty. Silent data
  loss, with no error at any point.

So PREFLIGHT looks for each resource a second time, without using any name label:

- every `coolify.managed=true` container carrying the resource **uuid** in its
  name, image or label values — the uuid is the one handle a rename cannot touch;
- every container mounting a volume the plan intends to migrate, via
  `docker ps --filter volume=`, which reads no labels at all.

Anything the second search finds that the first did not is reported as a refusal
naming the container and the exact label that moved. This can only ever find
*more* containers than the label query, never fewer, so it cannot cause a
migration to under-copy; and it runs at PREFLIGHT, so the cost of being wrong is
a few seconds rather than a created target and a rollback.

Found on 0047-20, 2026-08-26: a healthy container, up three days, invisible
because its project had been renamed since it was last deployed.

## What "the target is healthy" means

The health gate polls the **target's daemon**, not Coolify's status column, for
the same reason the stop gate does: every deploy endpoint is asynchronous, so
"start returned" says nothing. Two things it deliberately does not demand.

**Not "every container is running".** `docker ps -a` lists what a compose stack
*finished* with as well as what it runs — a migration step, a permission fixer,
anything one-shot sits at `exited (0)` forever. The source can never contradict
that reading, because over there an exited container is the *success* condition.
So the test is: at least one container serving, none broken, none still moving.
Broken means a non-zero exit, `dead`, or a restart loop, and each of those still
holds the gate shut for the full `deploy_timeout`.

**Not the whole project.** The filter is the resource's own three name labels,
the same ones PREFLIGHT and the pre-stop mount capture use. Filtering on project
plus environment alone also matches resources on the target server that this
migration never touched and that are legitimately stopped there.

A timeout names every container it saw with its state and exit code. If it saw
none, it re-asks by resource **uuid** — the probe described above, pointed at the
target — so the refusal says whether the deploy failed or the filter is blind.

Found 2026-08-27: a stack serving traffic while the gate waited out its entire
15-minute window, because one compose service had done its job and exited.

## Why a SIGKILL is fatal, and when it is not

A container that exits with 137 hit the stop timeout and was killed. A killed
database has not flushed. Mirroring an unflushed data directory byte-exactly just
gives you a faithful copy of corruption — so this is a hard failure with no
`--force`. Raise the resource's stop grace period and retry.

That reasoning is about the **bytes**, not about the signal, and the check is
scoped to match. QUIESCE records, before it stops anything, which containers
mount the volumes in the manifest. A kill is fatal when the killed container is
one of them, or one that record does not know. A kill of a container that owns none of the data being copied — an
application server, a worker, a sidecar that ignores SIGTERM — is reported with
its name and does not stop the migration: no byte it could have torn is going
anywhere. Raise that resource's grace period anyway; an unclean stop is a bug in
its shutdown path, just not one this migration inherits.

## Migrating a stack that is already stopped

Supported, and safe for the same reason the label probe exists. A stopped stack
has no containers to inspect, and `docker ps` answers an empty list rather than
an error — so "no containers" used to be ambiguous between a stopped resource
and a filter that could not see a running one, and QUIESCE refused rather than
guess.

PREFLIGHT removed the ambiguity: it looks for every resource by **uuid** and by
**mounted volume**, using no name label at all, and refuses when it finds a
container the label query missed. Reaching QUIESCE with nothing found therefore
means the stack really is down. `reconcile` then migrates every declared
persistent storage whose docker volume exists, whether or not anything mounts it
— the API is the intent, `docker volume ls` is the residue — and warns about any
volume that looks like this stack's and is *not* being moved.

What is genuinely lost is discovery of a mount that appears in no Coolify API: an
anonymous volume, or a bind mount the compose does not declare. Only a container
would have shown it. That is stated as a warning in the plan you confirm, next to
the list of volumes that will move, rather than as a refusal — refusing makes a
stopped stack permanently unmigratable, which is a worse answer than an informed
operator.

## Coolify's Docker cleanup cannot prune the data in flight

A server with **Delete unused volumes** on runs `docker volume prune -af` as
part of Coolify's Docker cleanup: on its schedule, whenever disk usage crosses
the threshold, and on any manual run (the API's run endpoint can force the
volume prune per request even with the setting off). That prune deletes every
volume **no container references** — and a migration creates exactly those.
Coolify's stop removes the source's containers, so from QUIESCE on nothing
references the source's volumes; and the target's volumes are filled in COPY
while nothing mounts them yet.

So the migration **pins** them: before the stop on the source, and before the
first byte on the target, it creates a container that references every one of
those volumes and is never started. Docker counts a created container as a
reference; it carries no `coolify.*` label, and Coolify's container cleanup only
removes `coolify.managed` containers; its image is an empty one imported on the
server, so there is nothing to pull. The mounts are read-only and nothing runs,
so a pin writes no byte and changes no ownership. Pins are named
`bg-coolify-migrate-pin-<migration id>-<side>-<hash>` and labelled with the
migration id, which is how the tool finds them again after a crash.

A pin is released when Coolify's own containers reference the data again:

- **Target**, at FINALIZE, once a target container mounts each volume. A copied
  volume that no target container mounts keeps its pin, and the run report
  names it — under DELETE it is the only copy left.
- **Source, DELETE**, at FINALIZE before the delete. Coolify cannot delete a
  volume a container references, and says nothing when it fails to.
- **Source, KEEP/RENAME**, at FINALIZE after the rename. The kept source then
  has no containers, so on a server that prunes unused volumes it is **no
  fallback copy**: the next cleanup deletes its volumes. The plan says so for
  every server with the setting on; turn it off there, or back the data up,
  if you want one.
- **Source, rollback**, as the very last step, once running containers of the
  restarted source keep every volume mounted for a settle window
  (`STOP_TIMEOUT`, at least two minutes): a container seen once is no evidence
  — Coolify removes a restarted container that fails its health check, and a
  stop already in its queue can still land. If that does not happen within
  `DEPLOY_TIMEOUT`, or the restart failed after a stop was requested, the pin
  stays and the report says so: once the source runs,
  `coolify-migrate unpin <id>` removes it (never a second `rollback`, which
  would redeploy the running source).

A rollback can be run again — the report asks for it when a target had to be
kept or a restart failed — and every compensation is then replayed. The source
restart is not: each resource is restarted at most once per stop (journalled
per resource), because `/restart` is a full stop and start and the source has
been serving since the first rollback. A restart that failed is retried.

Only a **running** container counts as a reference: before 4.4.4 Coolify's
cleanup prunes stopped resource containers right before the volumes. A volume
nothing mounted before the migration — a stale storage row's, say — gets a pin
of its own, labelled `idle`; no restart will mount it, so a rollback removes
that pin without waiting, which leaves it exactly as exposed as before.

A **delete** finalize refuses while anything but this migration's own pins
mounts a source volume — typically a pin an earlier, rolled-back migration of
the same source had to keep. Coolify's delete would leave such a volume in
place without a word. If a delete fails part-way, the sources not yet deleted
are pinned again until a resume finishes the step.

The tool never changes the server's cleanup setting: a crash would leave it
changed, and a manual run overrides it anyway.

## Nothing deploys a stack the run holds still

From QUIESCE to FINALIZE the run holds two stacks still: the stopped source, and
the target CREATE made but START has not started. Coolify asks none of its
deploy triggers whether a migration is running. A git push deploys every
application with auto-deploy on, a pull request a preview wherever previews are
on, `POST /deploy` by uuid or tag whatever it names, and a deployment queued or
building when the stop runs starts after it — Coolify's stop cancels none. A
target shares its source's repository (a GitHub App's repository id, a manual
webhook's secrets), so one push reaches both: a revived source writes what the
copy never sees, an early target serves hosts that still resolve to the source.

**What is switched off, and when.**

- **CREATE**: every target application is created with auto-deploy off, and no
  target gets tags yet — CREATE only reads the source's tag names.
- **QUIESCE, first**: every source application's auto-deploy goes off, and its
  preview deployments where they are on — from Coolify 4.2; before, the API shows
  neither setting, and the plan says to switch previews off by hand. The
  original values are journalled before the switch. Then the run waits, up to
  `DEPLOY_TIMEOUT`,
  for every source deployment still queued or building; one that does not end
  refuses the run before anything is stopped. The tool never cancels a source
  deployment.
- **FINALIZE, after the cutover**: each target gets its source's original
  auto-deploy and its tags. Never fatally: a target that could not be switched
  is named in the report with what to set by hand. Preview deployments are not
  carried; the plan says so where the source has them on.
- **Under `keep` and `rename` the kept source stays disarmed** — auto-deploy and
  previews off, for good, and FINALIZE says so: it shares its repository and
  webhook with the target, so a push would deploy the stale copy beside it.

**What it does not switch off.** A CI call to `POST /deploy` by uuid or tag, a
manual deploy, the dashboard, the API and MCP bypass auto-deploy. The plan says
so: pause them from QUIESCE until FINALIZE. A kept source keeps its tags, so
after the run a tag deploy still reaches it — and nothing checks the source any
more.

**What a rollback gives back.**

- After FINALIZE, **first**: each target's auto-deploy goes off again, and the
  tag names FINALIZE attached are detached — exactly those, so a tag someone
  added since stays. FINALIZE journals every target before it arms it, so this
  holds after a crash mid-FINALIZE too. An armed target would be redeployed by a
  push between its stop and its delete, on the volumes the rollback drops.
- Before a target is stopped, its own deployments still queued or building are
  cancelled: a stop holds none back, and one landing later would serve the
  claimed hosts beside the restarted source.
- Right before the source's restart, its auto-deploy and previews come back —
  only what the disarm took, and **once per disarm**: running
  `rollback <id>` again does not switch back on what you switched off since.

**Checked, not assumed.** At the start of COPY (target), its end, the end of
VERIFY, the DNS gate on every attempt, START before its first request and
FINALIZE before it touches the source, the run asks both daemons again. A source
breach is a container running, one that started after the stop gate proved the
stack down (its `StartedAt`, or a `start` in the daemon's event log), or — for an
application — a row in its Coolify deployment history the stop did not see
ended. A target breach is any container carrying a target's uuid that ran before
START asked for it. A breach is never a warning and has no flag:

- before START has asked for a target, the run **rolls back**. The source, never
  deleted before FINALIZE, keeps what it wrote;
- once START has asked, it **blocks** (exit 5, resumable) and undoes nothing: the
  DNS gate let the target start, it may have served users, and a rollback would
  delete what they wrote. Stop the source, cancel its pending deployments, then
  `resume` — or `rollback` by hand;
- a check that cannot be answered — a server's Docker daemon that does not
  answer over SSH (its containers, an inspect, the event log), a deployment
  history Coolify does not give — never passes: it rolls back before START and
  blocks after it. Every read of a check is still asked, so a breach found beside
  it is reported first.

Coolify's scheduled volume backup (4.3+) reads a source volume on its schedule
whatever the source's status. A container that only **reads** a migrated volume
and carries no label or uuid of the stack is no revival; every writer is.

The daemon keeps only its last 256 events, and none across a restart. A source
container that started and was removed again before that window cannot be ruled
out: for an application the deployment history still shows its deploy, for a
service or database nothing does (`containment.event_log_gap` in the log says
when the window fell short).

## Source and target are two servers, and two machines

- **One server record on both sides is refused** at plan time. The DNS gate
  places a host by the addresses only one side answers as; on one server every
  address is both sides', labels kept verbatim would declare the source's
  routers twice on one proxy, and bind mounts would be copied onto themselves.
- **One machine known twice** (localhost and its public IP, or two SSH ports) is
  two server records. PREFLIGHT compares the Docker engine ID of both daemons and
  refuses when they match: every source check would see the running target as
  the source started again. A daemon that does not answer refuses nothing (the
  log says `preflight.daemon_id_unread`). Two machines cloned together with
  Docker's data root share the ID: remove `engine-id` there and restart Docker.
- **Every resource runs on the source server.** The run discovers, stops and
  copies an environment on ONE server, its first resource's. A resource on
  another would be looked for there and not found — nothing copied, an empty
  container list read as stopped — so the plan refuses it, and one whose server
  the API does not name.

## Bind mounts are copied path to path, on the servers

A named volume can only ever touch itself; a bind mount is an arbitrary host
path, so copying one is an arbitrary write on the target server and removing it
an arbitrary `rm -rf`. Each of those has an explicit rule.

**What is copied.** A directory or file in the resource's own Coolify directory
(a compose's `./data` resolves under `/data/coolify/{applications|services}/{uuid}`),
and an absolute host path outside the server's own trees, when a Coolify storage
declares it. Coolify only *creates* such a directory on a new resource, so what
is in it is data. A file Coolify writes from content kept in its storage row is
not copied where the target's row gets that content — a plain application, a
git compose application, a template service; CREATE reads the row back — and
copied where it arrives without (a service created from a raw compose). The
Docker socket and read-only system paths are the target server's own.

**Where it lands.** On the host path the **target's own storage row** names at
the same mount path, read back after CREATE — never the source's path with its
uuid replaced. rsync runs on the servers with the volumes' flags
(`--numeric-ids`, never `chown`; nothing through your workstation), and VERIFY
compares content and metadata like a volume's.

**What is checked first.** At PREFLIGHT, each source path must be a directory or
a regular file, and no container outside the plan may share it: QUIESCE does not
stop that container, so it would keep writing during the copy. At the end of
CREATE, while the source still serves, every target path must be absent or
empty, with no symlinked parent, mounted by no container, and the target
resource's own — never a system path, Coolify's state or another resource's
directory. Anything else refuses with the source never stopped.

**Refused at plan time**: a writable bind of the server's own paths (`/etc`,
`/usr`, `/var/lib/docker`, `/root` … and `/`, `/data`, `/home`, `/srv`, `/opt`
themselves); a writable bind of the resource's whole Coolify directory; a bind no
Coolify storage declares (custom docker run options,
`bind.create_host_path: false`); a database's host-path, directory and file
storages (CREATE carries none — what Coolify writes from the database's settings
is skipped); a plain application's binary or over-5-MiB file mount.

**A host-wide agent** — a container that mounts `/` writable, like Portainer's
agent — could write into a bind path during the copy. It is a warning, in the
plan and again in the run: make that mount read-only or stop the container until
the migration has finished. Every other container sharing a path refuses.

**What a rollback removes, and never removes.** It removes on the target only
the paths COPY created, each journalled before it was written, each removal
journalled the moment it is gone, so a second rollback never deletes again. It
never removes a path that was already there, empty — inside the target's own
directory Coolify's delete of the target takes it, outside it the report names
it for you to empty — nor a system path or Coolify's own state, nor, after a
`keep` or `rename` finalize, a copy whose source bind is gone (kept, and the
rollback fails loudly). After such a finalize the rollback guard refuses up front
when a copied bind source is lost. Coolify's `delete` never removes a host path
outside the resource's directory either: a `delete` finalize leaves the source's
absolute bind paths on the source server.

## Security invariants

Enforced in code. See `AGENTS.md` for the authoritative list.

1. **Never `chown`.** `rsync --numeric-ids` preserves uid/gid numerically.
   Coolify's own clone hardcodes `chown -R 1000:1000`, which corrupts every DB
   volume (postgres/mysql/redis = 999, clickhouse = 101). That single line is why
   upstream disabled the feature.
2. **Never route data through the operator's workstation filesystem.**
3. **Never disable host-key checking.**
4. **Never write SQL to `coolify-db`.**
5. **Never log or journal secrets.** The journal *raises* rather than redacting —
   a redaction hides the caller's bug.
6. **Never start a target whose FQDN still resolves to the source.**
7. **Never delete the source before verification passes.**
8. **Never swallow a stop failure.**
9. **Never string-replace a UUID to derive a volume name.**

## Volume pairing

Volume names **cannot** be preserved. `POST /storages` forces
`name = '{new_resource_uuid}-{name}'`, and the DB model hooks force
`{engine}-data-{new_uuid}`. The target's names are whatever Coolify decides.

So we create the target, let Coolify materialise its own volumes, read them back,
and pair source to target by **`mount_path`** — the one key that is stable,
because it is a property of the container rather than of Coolify.

The alternative — string-replacing the uuid — is how coolify-mover silently loses
every service volume: the volume is named after the *parent service's* uuid, the
tool replaces the *sub-application's*, the replace matches nothing, and Docker
auto-creates an empty volume at deploy with no error.

An ambiguous or unpaired volume is **refused**, never guessed at. An unpaired
source volume is data left behind; an unpaired target volume is one that starts
empty.

## Verification

Two manifests per side, both required:

- **Content** — SHA-256 of every regular file, hashed in parallel.
- **Metadata** — type, mode, uid, gid and symlink target of every entry.

Content alone is not enough. Two files with identical bytes but different
ownership hash identically, and ownership is what decides whether Postgres
starts. `sha256sum` also cannot read sockets or FIFOs, and a Postgres data
directory routinely contains one.

## Rollback

Every state that mutates anything has a compensating action, journalled to disk
with enough information to run after a total crash of your machine.

```text
CREATE_TARGET  -> delete the target (only once its source holds its domains);
                  give the source its own domains back, then its auto-deploy
                  and preview deployments; then, last of all, unpin the
                  source's volumes
QUIESCE        -> restart the source
COPY           -> drop the target's volumes and remove what COPY created for a
                  bind mount; revoke the ephemeral key
START_TARGET   -> end the target's deployments, then stop the target
FINALIZE       -> switch the target's auto-deploy off and detach the tags
                  finalize gave it; restore the source's name
```

Compensations run in reverse: the target must be stopped before its volumes are
dropped, and its volumes dropped before the resource is deleted, or we leak
volumes nothing references. A full rollback after a finished run therefore goes:
disarm the targets, restore the source's name, stop the targets, drop their
volumes and bind copies, revoke the key, restore the source's domains and deploy
switches, restart the source, delete the targets, unpin the source.

Two steps are moved forward: **the source's domains and deploy switches are
restored before the source is restarted.** A domain change in Coolify only
writes its database; the proxy labels are baked into the container at deploy
time, and the restart is a deploy. Restarting first brought the source back
without its custom hosts. The restore overrides a domain conflict
(`force_domain_override`) only when every holder Coolify names is this
migration's own — never a third party's resource. A settings-only change
deploys nothing, so the source comes back up as it was configured.

## Domains change hands make-before-break

A custom domain (`shop.example.com`) always has a live holder of this migration:

* **CREATE never writes to the source.** The target is created without the
  custom hosts its source still holds, passes its checks, and then claims them,
  overriding Coolify's conflict check only when every holder it names is this
  migration's own (its sources and targets). The target is read back and must
  hold every one; a third-party holder refuses the migration before the source
  is stopped.
* **FINALIZE releases the source's custom hosts last** — after the rename and
  the key revoke, journalled before it happens — under `keep` and `rename` alike
  (`delete` releases them by deleting). Server-bound and generated hosts stay
  on the source. Each source is released only once its target is read to hold
  every one of them right then: a deploy can drop a compose service's domain
  (the compose is reloaded from git, and a service renamed there since CREATE
  loses its entry). Otherwise the stopped source keeps them and the run report
  says which host the target lost.
* **Releasing a domain stops the routing only where Coolify manages the
  labels.** With readonly labels off, Coolify keeps an application's
  `custom_labels` as stored when its domains change, and every deploy writes
  them into the container: a kept source would route the moved hosts again the
  next time anything deploys it. The plan refuses `keep` and `rename` for such a
  source (`delete` removes it); one switched to hand-kept labels after the plan
  is released all the same but reported as still routing, never as released.
  A router written into a compose is added to every deploy as well — of a
  dockercompose application and of a service alike, whatever its readonly
  labels — so the plan refuses `keep` and `rename` where the proxy still serves
  one naming a moved host: a Caddy site label, or a Traefik router on a compose
  service that sets `traefik.enable=true` or keeps a domain after finalize
  (Coolify's Traefik serves only containers labelled so). What the plan cannot
  see — a host built from a variable, a proxy edited to expose every container,
  the env rows minio, logto, garage and silo are routed from — is a warning.
  Finalize checks again, against the hosts the source held before the release,
  and reports such a source as still routing, never as released.
* **A rollback before FINALIZE writes nothing to the source's domains**: it never
  lost them. After FINALIZE the source gets them back BEFORE it is restarted, and
  a target that holds them is deleted only once the source holds them again. If
  the source cannot take them back, the target is kept (stopped), named in the
  report, and the rollback ends `rollback_failed` — give the source its domains,
  then `coolify-migrate rollback <id>` again.

Why: from Coolify 4.4.0, a DNS record Coolify manages at Cloudflare is DELETED
when a hostname is removed from its last live holder, and never recreated. A
hand-over in this order leaves Coolify nothing to do but re-reference the
record. Coolify never re-points a record on its own either, so the DNS cutover
stays yours — see the plan warning for Cloudflare-hosted domains.

**Rollback is cheap because the source is never destroyed until FINALIZE.** That
is the one thing Geczy's script gets right, and it is the backbone of the whole
safety story. It is also why a rollback is **refused** once a FINALIZE with
`delete` has begun: the target then holds the only copy of the data, and every
remaining compensation aims at the target. FINALIZE journals its policy before
it touches anything, so the refusal holds even when it died part-way.

After a `keep` or `rename` finalize the source still exists, but nothing
protects its data any more: its pins are released, and on a server that prunes
unused volumes the next cleanup deletes them; a kept source can also be deleted
by hand. So a rollback that follows first **looks**: every source resource must
still exist in Coolify; every volume the migration copied must still be on the
source server, and still the volume COPY read — one pruned and recreated empty by
a redeploy keeps its name but not its creation time; and every bind mount it
copied must still hold what was copied (present, a directory or file as before,
not empty where it held data). If anything is missing it is refused, nothing
undone — the target holds the only copy. If all is there, the volumes are pinned
again before anything else runs, so no cleanup can take them before the restart
mounts them. A rollback after the target was started always discards what was
written to the target since; the confirmation prompt says so.

A rollback cannot move DNS. It re-resolves every custom host at its end: a host
now pointing at the target (found by the gate, accepted, or changed by hand) is
listed to point back at the source, and one whose record vanished since the plan
is listed to recreate.

## DNS is checked against the plan, per host

The plan records what each custom host resolved to (hosts, addresses, TTL and
the zone's nameserver names — never a secret), and the journal keeps it. The DNS
gate blocks, per host, a domain still on the source (a cutover: `--accept-dns`
proceeds in parallel), one on **neither** server — a CDN, proxy or load balancer
whose origin may still be the source, for every provider — one that resolved
at plan time and resolves to nothing now, and one that resolved at plan time
and whose lookup fails now (a timeout is no deletion, but it shows nothing
either; a resume asks again). The last three are accepted only by name
(`--accept-dns-host HOST`). Each server's address set includes its
wildcard base, the public address custom records usually point at; an address
both sets hold (a shared wildcard, one CDN in front of both) proves neither, so
a host on it alone blocks like one on neither server. CREATE
re-checks the plan's hosts while the source still serves and refuses, with
nothing stopped, when one moved or vanished.

A crash mid-step is covered too. CREATE journals each target and each restore
body before it writes them, so `coolify-migrate rollback <id>` also undoes the
step a run was *inside* when it died, not only the ones it finished; `resume`
first undoes an interrupted CREATE, then creates afresh — never a second set of
targets; the fresh targets may take their domains from the deleted ones, which
Coolify before 4.3.11 still lists until its delete job has finished. QUIESCE journals that it asked for a
stop *before* asking: from then on the source is restarted on rollback even if
QUIESCE never completed (a SIGKILLed data holder, a stop gate that timed out),
and a crash before that request leaves a running source alone.

If a compensation itself fails, the remaining ones still run — a failure to
delete the target must not also prevent restarting the source — and the run exits
`8` naming what is broken and where the journal is. A domain restore that fails
names the source and the exact domains to set back. We never compensate a
compensation.

## Accepted risks

Stated plainly rather than papered over.

- **A rebuild is never byte-identical, and a tag is not a version.**
  `git_commit_sha` does not pin a deploy: `check_git_if_build_needed()` resolves
  `git ls-remote refs/heads/{branch}` and overwrites it, and the API never sets
  the `rollback:` flag that would bypass it. `docker build --pull` is forced, so
  unpinned `FROM` tags refresh on every build. And `postgres:latest` resolves to
  whatever it points at today.

  We do not try to prevent any of this — we build the target exactly as the
  source is configured, then say what could still differ and let you decide. The
  question we owe you is a concrete one: not "may pull a newer image" but "may
  cross a major version and refuse to start on the copied data". See
  [drift](troubleshooting.md#drift-needs-my-decision-exit-4).
- **~25 `ApplicationSetting` fields cannot be compared.** Before Coolify 4.2
  `GET /applications/{uuid}` does not load the `settings` relation; from 4.2 it
  does, nested under `settings`, where the drift check sees one opaque value —
  yet several of those fields are settable, a write-only asymmetry. We recover what
  Docker can prove (Traefik labels expose `is_force_https_enabled`,
  `is_gzip_enabled`, `is_stripprefix_enabled`; networks expose
  `connect_to_docker_network`) and surface the rest as explicit questions. We
  never guess.
- **Compose comments and formatting are destroyed** on the service path: Coolify
  round-trips `docker_compose_raw` through `Yaml::dump(Yaml::parse(...))`.
- **Registry logins are per server, and never copied.** They live in the SSH
  user's `~/.docker/config.json` on each server, and no API carries them to
  another server. An application's deploy pulls and pushes in a helper container
  that mounts that one file, so on a non-root server a login made with
  `sudo docker login` (root's) does not count for it. Services and databases pull
  on the host, and read that file too from Coolify 4.5.1 (before, they ran under
  sudo with root's). Nothing pulls an image before the stop: the target's first
  pull is START. So log the target in to every private registry first, as its
  SSH user (Servers > Registries in Coolify, or `docker login` without sudo).
  From Coolify 4.4 the plan compares what `GET /servers/{uuid}/registries` lists
  for both servers and warns about each image whose registry the source is
  logged in to and the target is not, and up to 4.5 about the image name a build
  pushes to (CREATE carries it there, and a failed push fails the deploy). Only a
  warning: a public image needs no login at all.
- **A deploy by uuid or tag still reaches a stack mid-run.** CI calls to
  `POST /deploy`, manual, dashboard, API and MCP deploys bypass every switch.
  The containment checks find what they start and stop the run, but cannot
  prevent it — pause them from QUIESCE until FINALIZE. After FINALIZE nothing
  checks a kept source, and it keeps its tags.
- **Anonymous volumes are refused.** Docker names them with a random 64-hex id
  that cannot be reproduced on the target, and there is no stable key to pair
  them by. Refusing beats silently starting with an empty volume.
