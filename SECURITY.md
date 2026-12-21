# Security Policy

## Reporting a vulnerability

Please report security vulnerabilities privately through
[GitHub private vulnerability reporting](https://github.com/Tojaj/my-first-bank/security/advisories/new).

Do not report vulnerabilities in public issues, pull requests or discussions.

Include what you can: the affected version or commit, steps to reproduce, the impact you expect,
and any proof of concept. Reports are acknowledged as soon as practical; please allow time for a
fix before any public disclosure.

## Supported versions

Only the latest commit on `main` is supported. Once tagged releases exist (planned for M6), the
latest release is supported as well. Older releases and forks are not.

## Scope

In scope:

- The application code in this repository.
- The container image built from this repository.

Out of scope:

- Deployments exposed beyond the home LAN or a VPN. The app is designed for LAN and VPN access only,
  over plain HTTP in the MVP. Internet exposure is outside the MVP and not covered by this policy.
- The host operating system, hardware, network equipment, time source and backup storage that the
  operator provides.
- Social engineering of maintainers or users.

The [threat model](THREAT_MODEL.md) describes the assets, trust assumptions and known residual risks.
Reports that show a control in the threat model does not hold are especially welcome.
