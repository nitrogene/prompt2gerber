# Security Policy

## Supported Versions

Security fixes are applied to the latest released version of `prompt2gerber` (`0.1.x`).

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues.

Instead, report them privately using [GitHub Security Advisories](https://github.com/nitrogene/prompt2gerber/security/advisories/new).

Please include as much of the following information as possible:

- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof-of-concept
- Affected `prompt2gerber` version, OS, and external tool versions (`kicad-cli`, FastRoute)

## Scope Notes

`prompt2gerber` executes local `kicad-cli` commands and downloads/executes the FastRoute autorouter binary. Reports covering unsafe binary downloads, path traversal in workspace/archive handling, or command-injection issues in CLI/MCP adapters are especially welcome.
