---
name: mise-config
description: >-
  Use when creating, restructuring, or reviewing a repository's mise configuration: where mise.toml
  lives, splitting tasks into .config/mise/conf.d/ fragments, per-worktree dev servers with mise
  daemons, or age-encrypted secrets in .config/mise/conf.d/secrets.toml. Triggers on "set up mise",
  "split mise.toml", "mise is getting big", "add a dev server", "mise daemons", "add a secret".
---

# mise configuration

## Scope

Apply this layout only in repositories the user owns. In forks (`~/code/forks/`), third-party
clones, and repositories whose own instructions set mise conventions, follow theirs instead.

## Layout

- Main file: keep the repository's existing location and name, any name mise loads (`mise.toml`,
  `.mise.toml`, `.config/mise.toml`, `.config/mise/config.toml`, ...). When creating one, ask the
  user where it goes. Avoid `.config/mise/mise.toml`: its config root is `.config/mise/`, so
  relative paths and tasks resolve there instead of the project root.
- Local file: optional, always gitignored, beside the main file with the matching name
  (`mise.local.toml`, `.mise.local.toml`, `config.local.toml`). It holds values only the user needs.
- The main file holds `[env]`, `[tools]`, `[settings]`, and `min_version`. Keep `[tools]` there: CI
  (`jdx/mise-action` `install_args`) and Renovate read tool versions from it.
- Everything else goes in `.config/mise/conf.d/<topic>.toml`, one topic per file (`dev.toml`,
  `web.toml`, `release.toml`), each with the tasks, daemons, and `[vars]` it uses. Fragments share
  the project root as config root. Use hyphens in fragment names; mise deprecated dots.
- Experimental features (daemons, age values) need `experimental = true` in the main file's
  `[settings]`; set `min_version` to the oldest mise release the config works with.

Long-running dev processes (watch servers, dev UIs, shared containers): follow
`references/daemons.md`.

## Secrets

Shared secrets live only in `.config/mise/conf.d/secrets.toml`, as age-encrypted `[env]` values and
nothing else. Values only the user needs go in the local file; plaintext secrets never go in a
tracked file.

- Agents never create, change, decrypt, or print a value. To add or change one, give the user the
  command to run in their own terminal:
  `mise set --age-encrypt --prompt --path .config/mise/conf.d/secrets.toml <NAME>`. Agents may
  rename or remove a key line; the ciphertext stays untouched.
- Secret names are the keys in `secrets.toml`; read them there, never through `mise env`.
- When the age key file lives inside the repository, the repository's `opencode.jsonc` denies
  reading it and denies shell commands that print the decrypted environment:

```jsonc
{ "action": "read", "resource": "*/age.txt", "effect": "deny" },
{ "action": "shell", "resource": "*mise env*", "effect": "deny" },
{ "action": "shell", "resource": "*mise set*", "effect": "deny" },
{ "action": "shell", "resource": "*mise * -- env*", "effect": "deny" },
{ "action": "shell", "resource": "*printenv*", "effect": "deny" },
{ "action": "shell", "resource": "*--no-redact*", "effect": "deny" },
```

Match the key file's real name and add its shell forms (`* age.txt*`, `*/age.txt*`). Shell patterns
stop accidents, not a determined command; keep the key file's real protection outside the agent's
reach where the repository allows it.

## Restructure an existing repository

1. Record `mise config ls`, `mise tasks ls`, and `mise ls --current`.
2. Move content into the layout above. Do not change task names, commands, or values in the same
   step.
3. If mise reports an untrusted file you created, run `mise trust <file>`.
4. Rerun the three commands and diff them against step 1: the same tasks and tools, plus the new
   fragment files.
5. Run one task from each fragment that uses relative paths, and `mise tasks info <task>` for any
   task with `dir`.
6. Update every reference to moved tasks or files: CI workflows, Renovate config, docs, and agent
   instructions.
