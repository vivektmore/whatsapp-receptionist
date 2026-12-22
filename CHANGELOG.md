# Changelog

All notable changes to this project are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Email the owner when the app fails (#24)
- Add kill switch, CodeQL, SBOM and security policy (#23)

### Documentation

- Add jump links under the README video
- Order README sections by build lifecycle (#27)
- Merge the two production sections into one (#26)
- Show code scanning, SBOM, security policy and kill switch in the readiness table (#25)
- Add production readiness table and operations guide (#21)
- Add Upwork link to the hire section (#22)
- Link the walkthrough video (#20)
- Compress the README GIF so the page loads faster (#19)

## [1.0.1] - 2026-12-20

### Fixed

- Tie staff replies to the patient shown in the inbox (#17)

### Maintenance

- Release 1.0.1 (#18)
- Set the monthly budget in the billing currency (#16)

## [1.0.0] - 2026-12-19

### Added

- Add PII/secret log redaction and prepare workflow hardening parity (#7)
- Initial implementation of whatsapp-receptionist

### Fixed

- Find migrations in the container and run the quick start in CI (#14)
- Make the live model, hosted simulator and deployment safe to run (#12)
- Lock down live mode and refuse default secrets (#9)
- Set logs_destination, ignore app image drift, and upgrade azurerm to ~> 5.16 (#6)
- Use psycopg sql.Literal for role DDL and --no-cov on Postgres CI step

### Documentation

- Show a recorded session in the README and accept live wording in the smoke check (#15)
- Add Production & Engineering Standards and team customization sections (#8)

### Build and CI

- Grant the permissions the reused CI workflow asks for (#13)
- Commit the Terraform provider lockfile and init with -lockfile=readonly (#11)
- Pin actions to SHAs and add pip-audit, Trivy and banned-word checks (#10)
- Bump astral-sh/uv from 0.13.15 to 0.14.0 (#4)

### Maintenance

- Align dependabot, workflows, and pre-commit with reference repos

