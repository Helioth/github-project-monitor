# Security policy

Only the latest version is supported.

## Reporting a vulnerability

Please do not open a public issue. Use [private vulnerability reporting](https://github.com/Helioth/github-project-monitor/security/advisories/new) on GitHub, with the steps to reproduce the problem. Never send a token. This is a spare-time project: there is no guaranteed response time and no bounty.

## What to keep in mind

- **Token**: it comes from GitHub CLI, from `GH_TOKEN` or `GITHUB_TOKEN`, or from the keyring of the desktop. It is held in memory, sent only to `api.github.com`, and never written to a file, a message or an export. A redirection is refused. The variable `GPM_GITHUB_API`, made for the tests, sends it elsewhere: the program then says where.
- **Rights**: the program only reads. With a classic token, GitHub has no smaller right than `repo` for the traffic. A fine-grained token can be limited to reading, in the repositories that you choose: Administration (the traffic), Contents (the releases), Issues, Pull requests and Commit statuses (the tests of the branch). GitHub does not open its Checks, where the results of GitHub Actions are, to these tokens: such tests may stay unknown. What a token cannot read in a repository that you maintain is said, and stays unknown.
- **History and settings**: they hold the names of your private repositories if you follow them, and the history holds their figures. Their folders are readable by you only. Exports are not encrypted.
- **Imported files**: each value is checked before anything is written, and only addresses of `https://github.com/` are opened.
- **Local clones**: Git never asks for a password, and never changes anything, except when you press Pull.
- **Updates**: About › Update now runs the code published on the `main` branch of this repository, after your confirmation.
- The program runs with your own rights, never as root, and has no network service.
