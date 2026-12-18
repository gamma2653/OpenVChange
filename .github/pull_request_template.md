## What this changes

<!-- What changed, and why. Link an issue with #number if there is one. -->

## How it was checked

<!-- Tests added or changed. For sound or devices, the system and the hardware it was tried on. -->

## Checklist

- [ ] `poetry run ruff check .` passes
- [ ] `poetry run pytest` passes, and a test covers the change
- [ ] `poetry run openvchange --smoke` passes
- [ ] `npm test` passes (only when `scripts/*.mjs` or `tests/node/` changed)
- [ ] A changeset in `.changeset/` describes a change users will notice, or there is none to notice
- [ ] `CLAUDE.md` and `README.md` still describe what the code does
- [ ] No preset, scene or settings key was renamed or changed in meaning (see [CONTRIBUTING.md](https://github.com/gamma2653/OpenVChange/blob/main/CONTRIBUTING.md#what-must-not-break))
