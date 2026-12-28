# True False Processor

**Application** · Source under review

Record structured statements, supporting evidence and follow-up decisions.

[Current scope](docs/STATUS.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

## Availability

The 0.9.0 alpha includes the Python evaluation code. The web workspace is incomplete because its HTML entry point is absent. [Release checks](docs/RELEASE_PROCESS.md) remain open.

## Try a small example

Start with [`examples/human-review-decisions.json`](examples/human-review-decisions.json).

Review the [0.9.0 alpha evaluation rules](SPEC.md) and [workspace guides](docs/index.md). Read a decision alongside its supporting evidence. Keep unsupported assertions unresolved. Check that a saved review retains the original input and the reviewer rationale.

## Scope and data

Treat evaluations as records tied to stated evidence. Keep unresolved claims visible and use fictional records for backup and restore tests.

Use fictional inputs in a separate workspace. Keep credentials, personal data, exports and backups outside the checkout.

## Check the source

Use a dedicated Python environment that meets the [project requirements](pyproject.toml). Install the Python `build` frontend in that environment before building a wheel. Start in a clean checkout at the repository root.

```sh
python -m build --wheel
```

These checks cover selected components. See [validation boundaries](docs/STATUS.md) before using the results to assess a release.

## License

[MIT](LICENSE) applies to the original project material. Third-party components retain their own terms.
