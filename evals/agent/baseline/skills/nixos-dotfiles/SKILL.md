---
name: nixos-dotfiles
description: Use when editing, reviewing, or rebuilding the NixOS dotfiles flake at ~/nixos-dotfiles - adding or changing modules, swapping packages, adding app config under config/, or debugging home-manager and nixos-rebuild problems.
metadata:
  opencode/slash: "true"
---

# NixOS dotfiles

NixOS from scratch, managed as a flake with Home Manager for the user
environment. Repo lives at `~/nixos-dotfiles`.

## Layout

| Path | Purpose |
| --------------------------- | -------------------------------------------------------------- |
| `flake.nix` | Inputs and the single `nixosConfigurations.nixos` output |
| `configuration.nix` | System-level NixOS modules |
| `home.nix` | Home Manager user config; imports everything under `modules/home/` |
| `modules/home/` | One file per concern: `shell`, `git-ssh`, `apps`, `packages`, `opencode` |
| `config/<app>/` | App config, symlinked into place (see below) |

Flake inputs: `nixpkgs` (`nixos-26.05`), `nixpkgs-unstable` (`nixos-unstable`),
`home-manager` (`release-26.05`, follows `nixpkgs`), `spicetify-nix`,
`mattpocock-skills` (a plain GitHub input, not a flake, supplying agent skills),
`ponytail` and `superpowers` (same, supplying opencode plugins), `noctalia`.

`home-manager.useGlobalPkgs` and `useUserPackages` are both `true`, so `pkgs`
inside `modules/home/*.nix` is the *system* nixpkgs, not a separate Home Manager
package set.

## Two package sources

This is the thing most likely to be got wrong. `modules/home/*.nix` receive two
distinct package sets:

- `pkgs` - stable `nixos-26.05`
- `pkgs-unstable` - `nixos-unstable`, threaded through via `specialArgs` in
  `flake.nix` and re-exported through `home-manager.extraSpecialArgs`

`packages.nix` therefore splits its list into a stable block and an unstable
block. Anything that wants recent upstream must come from `pkgs-unstable`;
anything that should track the release goes in `pkgs`.

Current split:

- stable - `ripgrep` `nil` `nixpkgs-fmt` `nodejs` `gcc` `yazi` `btop`
- unstable - `opencode` `vscode` `jetbrains.idea` `jetbrains.pycharm` `discord` `ollama`

## Rebuilding

```
update
```

An alias for `sudo nixos-rebuild switch --flake ~/nixos-dotfiles/#nixos`. It
needs `sudo`, so it cannot be run non-interactively.

To check evaluation before switching:

```
nix eval .#nixosConfigurations.nixos.config.home-manager.users.afonso.home.packages
```

`home-manager.backupFileExtension` is `"backup"`, so displaced files are kept
as `*.backup` rather than deleted.

## App config convention

Apps whose config is plain files live in `config/<app>/` and are symlinked into
place by the `configs` map in `home.nix`, using
`config.lib.file.mkOutOfStoreSymlink`. That means edits to the repo take effect
immediately with no rebuild.

Current symlinked apps - `nvim`, `alacritty`, `niri`, `noctalia`, `ponytail`
(just its `config.json`, holding the default level), plus `starship.toml` at the
top level.

Apps with a Home Manager module instead use the module - `neovim`, `zsh`,
`starship`, `git`, `ssh`, `noctalia`, `spicetify`, `opencode`. Those live in
`modules/home/apps.nix` or their own module file.

## Gotchas

- **Do not add a module-managed app to the `configDirs` list in `home.nix`.**
  That map sets `xdg.configFile."<name>" = { source; recursive = true; }`, which
  collides with the finer-grained `xdg.configFile."<app>/..."` entries the
  corresponding Home Manager module declares.
- **`opencode` is a module now, not a bare package.** It is declared in
  `modules/home/opencode.nix` via `programs.opencode.package`, and is
  deliberately absent from `home.packages`. Enabling the module while leaving
  it in `packages.nix` puts two different store paths in the profile with
  colliding `bin/opencode`.
- **Never use the array form of `skills` in `programs.opencode.settings`.** The
  installed opencode accepts only `{ paths = [ ]; urls = [ ]; }`. The array
  form is opencode v2 and is rejected by the v1 binary with
  `ConfigInvalidError`.
- **Skills come from two different places.** Locally authored skills live in
  `config/opencode/skills/<name>/SKILL.md` and are wired up by the path form
  `programs.opencode.skills = ./../../config/opencode/skills`. Upstream skills
  come from one flake input via `settings.skills.paths` - the
  `mattpocock-skills` `engineering` and `productivity` groups (27) - plus the
  directories the two plugins append, for 49 in total. Each path is scanned
  recursively for `**/SKILL.md`, so upstream's extra `skills/<group>/<name>/`
  nesting needs no flattening and does not have to go through `symlinkJoin`. The
  two mechanisms do not collide: `settings.skills` only writes a JSON key, while
  `programs.opencode.skills` owns the `xdg.configFile."opencode/skills"` entry.
  Never combine the path form of `programs.opencode.skills` with the
  attribute-set form - the latter emits `xdg.configFile."opencode/skills/<name>"`
  entries that collide with the former.
- **The catalog holds every skill; the system-prompt injection is a subset.**
  Verified: every skill on disk is in the catalog and invocable via `/skills`
  and the `skill` tool. What *is* limited is the `available_skills` list
  OpenCode injects into an agent session's system prompt - a session sees only
  a subset of the 49 there. Do not mistake that
  injected subset for the catalog. Note also that `opencode debug skill` no
  longer exists in the installed version (only `debug agents|config|paths`).
  If a skill is absent from the injected list, invoke it anyway; only if the
  `skill` tool itself errors should you fall back to the `read` tool on the
  stable path that `xdg.dataFile` provides:
  `~/.local/share/mattpocock-skills/<group>/<name>/SKILL.md`. Never quote the raw
  `/nix/store` path - its hash changes on every flake update. `permission.
  external_directory` in `modules/home/opencode.nix` allowlists that tree so
  those reads do not prompt; they sit outside the project, so without it
  `assertExternalDirectoryEffect` asks on every read.
- **`ponytail` is a plugin, not a skills-path entry.** It is wired up via a
  `writeTextDir` wrapper derivation (`ponytail-plugin` in
  `modules/home/opencode.nix`) that re-exports the store-path `ponytail.mjs`,
  because the current opencode loader only accepts *directory* plugin paths.
  No npm fetch, no version drift, `flake.lock` pins it, and the generated
  `opencode.json` keeps the input referenced so it survives
  `nix-collect-garbage`. It needs no build-time npm deps - every `require` in
  it is relative (`hooks/ponytail-instructions.js`,
  `hooks/ponytail-config.js`, `.opencode/plugins/ponytail-frontmatter.cjs`) and
  only Node builtins are imported. Do **not** also add its `skills/` directory
  to `settings.skills.paths`: the plugin appends that directory itself in its
  `config` hook, so listing it in Nix would scan it twice. It appends it last,
  which is the least-injected position (see the ordering note below), so prefer the
  slash commands - `/ponytail`, `/ponytail-review`, `/ponytail-audit`,
  `/ponytail-debt`, `/ponytail-gain`, `/ponytail-help` - over the skills, since
  only the slash set is guaranteed to appear in the injected prompt list.
- **ECC (`ecc` input) was removed - do not re-add it without reading this.**
  It was wired as a `runCommand` that vendored `.opencode/plugins` and
  `.opencode/tools` into the store, unpacked `zod` (imported by
  `tools/tool.ts`) from ECC's own `.opencode/package-lock.json`, and wrote an
  `index.ts` adapting its bare-function default export to `{ id, setup }`. It
  was dropped because, in this repo, it could not do what its README claims:
  Prettier (`post:edit:format`) and `tsc` (`post:edit:typecheck`) are gated on
  the `strict` hook profile and the default is `standard`, so neither ever ran;
  every "reminder" went to `client.app.log` (the log file), never to the model;
  `experimental.session.compacting` pushed a hardcoded inventory naming tools
  (`run-tests`, `git-summary`, ...) and "13 specialized" agents that were never
  registered - which then survives into compaction summaries as fact;
  `permission.ask` returned `{ approved: false }` on any throw and
  auto-approved `read`/`glob`/`grep` over the configured `ask` policy; and
  `scripts/hooks/skill-run-tracker.js` was not vendored, so every session
  warned that telemetry was disabled. There are no `.ts`/`.js` files here
  anyway. Verify any plugin load with `cd /tmp && opencode run --standalone
  --log-level debug --print-logs hi 2>&1 | grep "loading plugin"` - a failure
  appears as `failed to load plugin` with the cause. Uninstall a plugin by
  deleting its entry from `settings.plugin` and rebuilding; never
  `opencode plugin remove` (it edits the HM-managed `opencode.json`).
- **`ponytail` rewrites the system prompt of every session.** Its
  `experimental.chat.system.transform` hook appends the ruleset at the active
  level and returns early at `off`, and re-injects after the `context` and
  `compaction` session hooks. The default level is `ultra`, set by
  `config/ponytail/config.json` (`{"defaultMode": "ultra"}`), which `configDirs`
  in `home.nix` symlinks into `~/.config/ponytail`. That file, not
  `PONYTAIL_DEFAULT_MODE`, is the right lever: ponytail reads it from `$HOME` at runtime (`getConfigPath()` in
  `hooks/ponytail-config.js`), so it needs no wrapper and works under `ly`,
  which starts sessions without a login shell and so would not export a
  `home.sessionVariables` value. Resolution is the session flag first, then
  the env var, then this config file, then `full`, so `/ponytail lite|off`
  still takes effect (it writes the session flag, which outranks the file),
  while `/ponytail default <level>` cannot rewrite the symlinked file - edit
  the Nix option instead. The ruleset is in every
  request until someone runs `/ponytail off`. `command.execute.before`
  persists the level to
  `~/.config/opencode/.ponytail-active`, which lives in a Home Manager-managed
  directory but is not itself declared, so Nix neither tracks nor prunes it.
- **`opencode plugin remove` edits `opencode.json`, which is HM-managed.** To
  uninstall ponytail here, delete the `plugin` line from
  `modules/home/opencode.nix` and rebuild. `opencode plugin add/remove` is only
  safe for plugins you want outside this flake.
- **`settings.skills.paths` order decides which skills appear in the injected
  prompt list, not which are in the catalog.** Every listed skill is catalogued
  and invocable regardless of position, but the `available_skills` subset
  injected into a session's system prompt favours the early paths, and the
  directories the plugins append come after the ones listed here. Reorder the
  list to influence what an agent sees without having to invoke a skill
  explicitly.
- **Upgrade the upstream sources with `nix flake update mattpocock-skills
  ponytail superpowers`.** All three are plain GitHub inputs
  (`flake = false`), pinned by `flake.lock`. The skill paths are group
  directories rather than a name list, so an upstream rename does not break
  evaluation - it just changes what gets scanned.
- **Never install skills with `npx skills add ... -a opencode`.** That writes to
  `~/.config/opencode/skills/`, which Home Manager owns. Nothing prunes
  unmanaged entries there, so the install survives rebuilds untracked and is
  then moved to `*.backup` as soon as the same name is declared locally.
- **`https://opencode.ai/config.json` tracks v2, not the installed version.**
  It marks `permission`, `agent`, `provider`, `plugin`, `command`, `snapshot`,
  `autoupdate` and others as deprecated. Against opencode 1.x those are the
  correct keys. Validate against the running binary, not that URL.
- **`theme`, `keybinds`, and `tui` inside `programs.opencode.settings` trigger
  an eval warning.** Use `programs.opencode.tui`, which writes `tui.json`.
- **Skills are store symlinks, not out-of-store.** `programs.opencode.skills`
  declares the directory as `recursive = true`, so Home Manager creates
  `~/.config/opencode/skills/` as a real directory and `lndir`s the source into
  it: subdirectories are recreated as real directories and each *file* inside is
  a symlink into `/nix/store`. Editing `config/opencode/skills/` therefore needs
  a rebuild before opencode sees the change. This is deliberate and differs from
  the `mkOutOfStoreSymlink` convention used for the apps in the `configs` map.
- **Never commit secrets.** `git-ssh.nix` references `~/.ssh/id_ed25519` by
  path only; keep it that way.
