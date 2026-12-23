# Changesets

The files in this folder say what changed since the last release. The version
and the changelog are made from them.

## Adding a changeset

Any change that users would notice should ship with a changeset: a Markdown file
in this folder with a bump type and a one-line summary. Write it by hand, under
any file name ending in `.md`, and commit it along with your change:

```markdown
---
"openvchange": patch
---

Fix crackle when the pitch slider crosses zero.
```

Use `patch` for fixes, `minor` for new features, and `major` for breaking
changes.

## What happens next

The release workflow collects pending changesets into a version pull request.
Merging that pull request bumps the version, updates `CHANGELOG.md`, and
publishes a GitHub release with the Windows executable attached.
