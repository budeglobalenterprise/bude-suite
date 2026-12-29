# Support

Thanks for using bude-suite. This guide explains where to ask for help and what to include so a problem can be reproduced.

## Before opening an issue

- Read the README and the documentation in the docs folder.
- Check open and closed issues for a matching report.
- Confirm the behaviour with the current main branch.

## Reporting a problem

Open a GitHub issue and include:

- The bude-suite version or commit.
- Your Frappe and Python versions, the site name (without any password), and whether you installed with bench or Docker.
- The DocType, API endpoint or script involved.
- The request or steps you took, the expected result, and the actual result.
- Relevant logs or tracebacks, with personal data removed.

Never share API keys, tokens, passwords, or the contents of your .env file. Use .env.example as a guide to naming settings without their values.

## Asking for help

For quick questions and discussion, join the community on [WhatsApp](https://chat.whatsapp.com/KzGshLXYeaM9elVDAH1GaO). For bugs and feature requests, a GitHub issue is better, because it stays searchable for the next person with the same problem.

When asking for help, please include:

- what you expected to happen;
- what happened instead;
- the exact error message;
- the app, site and document type involved, where that applies;
- steps someone else can follow to reproduce the problem.

Please remove passwords, tokens, private customer data and other secrets from logs and screenshots before sharing them.

## Security reports

Do not publish details of a suspected security problem in a public issue. Open an issue that asks for a private reporting route, without including exploit details or secrets.

## Feature requests

Open an issue that describes the workflow you want to support, an example request or input, and how a successful result should look.

## Contributing a fix

See CONTRIBUTING.md for the development and test conventions before opening a pull request.
