# Contributing to Sevyn ID

Sevyn ID is a one-person open-source project (Kevon + AI agents). The rules
below keep it operable by one person.

## Ground rules

- **PRs only — no direct pushes to `main`.** Every change lands as a pull
  request. There is no standing merge order for this repo: merging is Kevon's
  word, per PR.
- **Decisions are Kevon's, one at a time.** If your work surfaces a product or
  architecture decision (hosting, IdP stack, server name, mail domain, signup
  rules), stop and surface it — do not decide it in the PR.
- **Small shippable pieces.** One PR per piece, in build order (see
  `README.md`). A PR that mixes pieces gets split.
- **Nothing goes live for real users until Kevon says so.** Local/dev and
  staging first; production exposure is a separate, explicit decision.

## Working on the stack

- Copy `.env.example` to `.env` and fill in the placeholders. **Never commit
  `.env` or any real secret** — all secrets live in `.env` (git-ignored) or in
  the deployment's secret store.
- The Compose file and `config/` are a skeleton until the local-stack step
  lands: placeholder values, `CHANGEME` secrets, TODOs where the real config
  goes. Do not present a skeleton file as a working config.
- Validate before pushing: `python3 -c "import yaml,sys; yaml.safe_load(open('docker-compose.yml'))"`
  (and the same for `dns/records.yaml` and any `config/**/*.yaml` you touch).

## Locked requirements (do not re-decide in a PR)

Apple-ID model; Matrix is a service behind the ID, never the account store;
email handles only for now, with the mail service a flip-a-switch addition on
a separate mail domain later; Element X via federation as the mobile bridge;
openness wins every conflict; GPL-3.0.

## License

Contributions are licensed GPL-3.0, same as the repo (see `LICENSE`).
