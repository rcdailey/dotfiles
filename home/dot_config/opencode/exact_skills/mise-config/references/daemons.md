# Dev servers as mise daemons

Use mise daemons (pitchfork) for dev processes that should run in the background, survive the
command that started them, and run once per Git worktree. Docs: <https://mise.jdx.dev/daemons.html>
and <https://mise.jdx.dev/daemons/worktrees.html>.

## Contract

- `mise run dev` (task `dev:start` with `alias = "dev"`) starts shared services, then this
  checkout's daemons, waits until they respond, and prints their URLs. Rerunning it starts only what
  is not running.
- `mise run dev:stop` stops this checkout's daemons, and shared services only when no other checkout
  still runs daemons.
- Output: `mise daemons logs <name>`; restart one with `mise daemons restart <name>`.
- The repository's AGENTS.md tells agents these servers are theirs to start, restart, and stop, and
  to run `dev:stop` when done.

## Declaring daemons

- Add `pitchfork` to `[tools]`, and set `[daemons_settings] namespace = "<repo>"` so IDs read
  `<repo>/<name>` in the main checkout and `<repo>-<hash>/<name>` in worktrees.
- Ports: `port = { auto = true, base = <main checkout's port> }`. The main checkout keeps the base;
  each worktree adds a slot (1 to 511) derived from its path. Pass the port to the process through
  the variable mise exports (`<NAME>_PORT`, `<NAME>_<PORT_NAME>_PORT` for named ports), by flag or
  environment override.
- A daemon with two adjacent default ports (for example an API and a management port): give both
  `stride = 2` so their worktree ports interleave. Otherwise keep bases at least 512 apart.
- Compare each port's worktree range (base to base + 511 x stride) with fixed ports of other local
  services, such as compose.yaml. mise avoids other daemons only; document any slot that collides.
- Readiness:
  `ready_cmd = { run = "curl -so /dev/null http://localhost:$<NAME>_PORT", timeout = "5m" }`. A
  fixed `ready_port` does not follow automatic ports, and watch processes stay alive after a failed
  build, so only a response proves the server works.
- Installs the process needs (package restore, dependency install): `init`, which runs before every
  start.
- Start the long-running command with `exec` so stop signals reach it.
- `proxy = false` unless the user has set up pitchfork's proxy; otherwise mise prints hostnames that
  do not route.
- A process that locks or writes per-instance data (database, cache, lock file): give worktrees
  their own data directory and keep the main checkout's default, so the user's dev data stays put.
- `[env]` values that embed a dev port read the exported variable, for example
  `CALLBACK_URL = "http://localhost:{{ env.WEB_PORT }}/callback"`.

## Shared services

Services with fixed ports, such as a compose.yaml stack, run once for every checkout:

- A `services` task starts them from the main checkout's file, so containers never mount a worktree
  that goes away:

```toml
[tasks.services]
run = '''
main_checkout="$(cd "$(git rev-parse --path-format=absolute --git-common-dir)/.." && pwd)"
docker compose -f "$main_checkout/compose.yaml" up -d
'''
```

- `dev:start` depends on `services`. `dev:stop` checks for other checkouts' running daemons before
  stopping them:

```toml
[tasks."dev:stop"]
run = '''
mise daemons stop
if pitchfork list --status running --hide-header | grep -Eq '^<repo>(-[0-9a-f]+)?/'; then
    echo "Shared services left running for another checkout"
else
    docker compose -p <compose project> stop
fi
'''
```

## Cleanup

After removing a worktree, `mise daemons prune` deletes its daemon state.
