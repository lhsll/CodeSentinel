## Summary

<!-- What changes, and why. One paragraph is usually enough. -->

## Area

<!-- Tick what applies. -->

- [ ] CLI
- [ ] REST API / WebSocket
- [ ] Discovery / static analysis / rules
- [ ] AI agents / model providers
- [ ] Repair / patch / worktree
- [ ] Sandbox / test runner
- [ ] Storage / migrations
- [ ] Plugins
- [ ] Packaging / installation
- [ ] Documentation / repository process

## Compatibility and migration notes

<!--
User-visible behaviour changes, configuration keys, CLI/API shapes, schema changes.
If none, say "none". Schema changes must ship with an Alembic revision.
-->

## Testing

<!--
Commands you ran and their outcome. Do not paste secrets, real API keys, or private source code.
-->

## Checklist

- [ ] The change is scoped to one problem and does not include unrelated refactoring.
- [ ] New or changed behaviour has tests, or the reason it cannot be tested is stated above.
- [ ] `uv run pytest` (or the relevant subset) passes locally.
- [ ] Lint and type checks pass where the touched files are covered.
- [ ] Documentation is updated when behaviour, configuration, or the plugin/extension contract changes.
- [ ] No credentials, tokens, personal data, caches, virtual environments, or build output are included.
- [ ] Public examples and images omit local paths, host names, run IDs, timestamps and raw logs. Any new screenshot has been reviewed before updating its digest.
- [ ] I have read `CONTRIBUTING.md` and `SECURITY.md`; this PR does not disclose a vulnerability publicly.
