# Minimal TestTube Example

A self-contained sample project with no external dependencies, no AI calls, and no proprietary assets.

Run from the TestTube repository root:

```powershell
$env:PYTHONPATH = "src"
python -m testtube doctor --project examples/minimal --manifest examples/minimal/testtube.manifest.json
python -m testtube check --project examples/minimal --manifest examples/minimal/testtube.manifest.json --policy examples/minimal/testtube.policy.json --tier pr
```

Run the release tier without `--capability hardware-loopback` to observe an `INCONCLUSIVE` verdict (exit code `2`):

```powershell
python -m testtube check --project examples/minimal --manifest examples/minimal/testtube.manifest.json --policy examples/minimal/testtube.release.policy.json --tier release
```
