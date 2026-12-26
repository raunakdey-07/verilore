# Stop a wrong value before it is merged

`verilore check` exits 1 when a file differs from approved memory. In a pull request that
makes a wrong price, a replaced decision or a banned word a red check, on the line that
has it, whoever or whatever wrote it. It needs no server, no key and no model.

This workflow reads the approved documents in `policies/` as they are in the pull
request, and checks every changed Markdown file outside that folder:

```yaml
# .github/workflows/approved-facts.yml
name: Approved facts
on: pull_request
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    env:
      VERILORE_LEXICAL: "1"   # no model download: `check` does not use one
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: "3.13"
      - run: pip install verilore
      - run: verilore init
      - run: verilore ingest-repo policies --corpus approved --strict
      - name: Check the changed files
        env:
          BASE: ${{ github.event.pull_request.base.sha }}
        run: |
          failed=0
          while IFS= read -r -d '' file; do
            echo "::group::$file"
            verilore check "$file" --corpus approved --allow-unsupported || failed=1
            echo "::endgroup::"
          done < <(git diff -z --name-only --diff-filter=d "$BASE"...HEAD -- '*.md' ':!policies')
          exit "$failed"
```

- `--strict` stops at a document that could not be read in full, so a policy that did
  not load is a red check and not a silent pass.
- `--allow-unsupported` leaves alone a price or date that approved memory does not
  mention. Take it out for copy that may only state approved values, such as a pricing
  page.
- Check the files where a wrong value matters. A changelog and an old post say what was
  true then.
- `check` compares exact things: values, limits, banned words and lines that were
  replaced. It does not judge tone or a paraphrase ([limits](../limits.md)), and its
  report names the rules that a person still has to read for.
