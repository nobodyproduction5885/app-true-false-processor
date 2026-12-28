# True False Processor · Current scope

Record structured statements, supporting evidence and follow-up decisions.

Treat evaluations as records tied to stated evidence. Keep unresolved claims visible and use fictional records for backup and restore tests.

## Validation boundaries

Start with the [source instructions](../README.md) and the [example or implementation](../examples/human-review-decisions.json). Compare the observed result with the expected behavior before relying on it.

Run `python scripts/check-public-source.py` with Python 3.10 or later for an offline link and inventory check. It does not install dependencies, start a service or validate application behavior.

## Test references

- [`tests/test_authoring_cli.py`](../tests/test_authoring_cli.py)
- [`tests/test_diagnostics_cli.py`](../tests/test_diagnostics_cli.py)
- [`tests/test_governance_privacy.py`](../tests/test_governance_privacy.py)

## Reporting results

Record the commit, operating system, tool versions, exact command and observed output. Distinguish source checks from interactive use, installation and release qualification. Mark checks that require unavailable inputs as unverified.

## Release readiness

Current public files describe the 0.9.0 alpha. Earlier release tests still expect private build records, past release decisions and historical packaging metadata. Keep those gates separate from current source checks. Do not publish from this checkout without a fresh packaging review.

## Effective context

The [projection schema](../src/true_false_processor/schemas/truth-projection-v1.schema.json) follows the [public serializer](../src/true_false_processor/truth_projection.py) and ledger definitions. It covers effective true statements with their origins and revisions. A matching digest checks content consistency. It does not establish authorship. Test compatibility with previous exports before migration.

## Known release blockers

The Python package can be built from source. The web entry point `src/true_false_processor/web/index.html` is absent. Keep browser and release acceptance blocked until the full interface is restored. Historical tests refer to an earlier private disposition, a dated audit and release metadata that the public tree cannot establish. The [local archive check](../scripts/verify_release_candidate.py) requires complete resources and grants no publishing authority.
