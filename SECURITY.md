# Security Policy

## Reporting

Please report suspected vulnerabilities privately to the repository maintainers. Do not open public issues containing credentials, private evaluation data, exploit details, or sensitive traces.

## Security invariants

- Never store API keys or provider credentials in source control.
- Treat model-generated content, tool outputs, retrieved documents, and traces as untrusted input.
- Do not allow candidate content to change evaluator definitions, gold answers, release thresholds, or harness code.
- Resolve all content paths beneath an explicitly configured workspace; reject path traversal and unsafe symlinks.
- Run untrusted evolution tasks in an isolated runtime with least privilege, resource limits, and no ambient credentials.
- Preserve immutable provenance and content hashes for every candidate and promoted version.
- Require explicit approval before production promotion unless a separately reviewed policy grants narrowly scoped automation.

## Evaluation data

Keep private test sets and gold labels outside the candidate-generation context. Redact secrets and personal data before traces are persisted or sent to model providers.
