# Security Policy and Trust Model

## Reporting Vulnerabilities

Open a private security advisory on `https://github.com/openrig-host/TestTube/security/advisories` or contact the repository maintainers directly. Do not include secrets or private user data in public issues.

## Trust Model (v0.1)

- TestTube executes commands declared in reviewed project manifests using explicit argv arrays (`shell=False`).
- Shell wrapper executables (`sh`, `bash`, `cmd.exe`, `powershell.exe`, `pwsh`) are rejected by manifest validation.
- Manifest-relative paths (`cwd`, `build_dir`, `paths`) reject absolute paths and `..` traversal escaping the project root.
- Out-of-tree build directories are accepted only via the explicit operator CLI flag `--build-dir`.
- Logs are size-capped and scrubbed for common credential shapes before persistence; raw sensitive local diagnostics should never be uploaded blindly to public CI.
- Treat manifests and test output from untrusted pull requests as untrusted input. Never run untrusted PR code on personal machines or self-hosted runners with secrets.
