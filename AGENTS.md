# Public source boundary

Use independently invented examples. Keep real account files, proprietary methods, private prompts, credentials, employer material and derived traces outside the checkout. Do not inspect adjacent projects for examples. Avoid network access in tests.

Run `git config core.hooksPath .githooks` in each clone. The hook requires Python 3 on PATH as `python`. Review every staged line, including metadata and generated artifacts, before committing. New paths require review of both allowlists. The hook checks paths and file types. It cannot determine whether ordinary text is confidential.

Use `python -B -m unittest discover -s tests` after installing the package. Changes to the claim contract require a counterexample and an explicit missing-evidence case.
