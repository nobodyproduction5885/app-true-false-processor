# True False Processor

**Application** · Source under review

Record structured statements, supporting evidence and follow-up decisions.

[Current scope](docs/STATUS.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

## Availability

This public 0.9.0 alpha includes a local web workspace and the Python evaluation engine. The [release process](docs/RELEASE_PROCESS.md) requires a separate decision before package publication.

Version `0.7.0` was a private, unpublished alpha. This source edition is public. No package publication has been approved.

## Open the workspace

In a new Python 3.11 or later virtual environment, install this checkout and initialize a separate folder with sample data. Choose an unused directory outside the checkout.

```sh
python -m pip install .
true-false-processor workspace init ../sample-review --title "Sample review"
true-false-processor workspace serve ../sample-review --no-browser
```

Open [the local workspace](http://127.0.0.1:8765/) on the same computer. Record a response, choose Previous and reload to confirm that it was saved. Stop the server with Ctrl+C.

Templates never contain saved responses or review history. Backups contain personal records when the workspace does. Keep both the workspace and its backups private.

## Try a small example

Start with [`examples/human-review-decisions.json`](examples/human-review-decisions.json).

Review the [0.9.0 alpha evaluation rules](SPEC.md) and [workspace guides](docs/index.md). Read a decision alongside its supporting evidence. Keep unsupported assertions unresolved. Check that a saved review retains the original input and the reviewer rationale.

## Scope and data

Treat evaluations as records tied to stated evidence. Keep unresolved claims visible and use fictional records for backup and restore tests.

Use fictional inputs in a separate workspace. Keep credentials, personal data, exports and backups outside the checkout.

## Check the source

GitHub Actions checks public documentation and runs release-readiness and privacy tests. The [release guide](docs/RELEASE_PROCESS.md) describes the separate local package and browser checks.

Use a dedicated Python environment that meets the [project requirements](pyproject.toml). Install the Python `build` frontend in that environment before building a wheel. Start in a clean checkout at the repository root.

```sh
python -m build
python scripts/verify_release_candidate.py --expected-version 0.9.0
```

These checks cover selected components. See [validation boundaries](docs/STATUS.md) before using the results to assess a release.

## License

[MIT](LICENSE) applies to the original project material. Third-party components retain their own terms.
