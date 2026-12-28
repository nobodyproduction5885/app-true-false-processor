# Release review

The 0.9.0 source identifies an alpha candidate. Build a fresh source archive and wheel, inspect the contents, test them in clean environments and record platform-specific results. A READY FOR OWNER RELEASE DECISION status does **not** authorize publication. Obtain a separate decision for any distribution.

[Workspace guides](index.md)

## Local checks

GitHub Actions runs read-only source and contract checks. Release checks run locally. The workflow cannot publish packages or create a release. Run `python -m pytest`, `python -m build` and `python scripts/verify_release_candidate.py --expected-version 0.9.0` locally. Inspect all thirteen supported schema kinds, including all eight workspace kinds plus `truth-ledger` and `truth-projection`. Run `workspace accept` separately on an isolated browser profile before claiming complete rendered acceptance.

The archive check inspects paths and selected metadata without extracting members. A successful check still leaves the publication decision pending. A new decision is required before releasing a package.

Keep 0.7.0 as the historical unpublished baseline. Verify the current candidate independently before making a publication decision.
