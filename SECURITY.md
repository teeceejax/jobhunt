# Security

## Reporting a vulnerability

Please don't open a public issue. Use **Security → Report a vulnerability** on
the GitHub repository to report privately. Include what you found, how to
reproduce it, and the version.

## Scope and assumptions

jobHunt is a single-user application meant to run on your own computer.

- By default it listens only on localhost, checks the `Host` header, and refuses
  cross-site writes.
- `JOBHUNT_TOKEN` adds a password. It is not a multi-user login system, and it
  needs HTTPS to be safe over a network.
- The Docker setup uses a default database password and publishes the database to
  localhost only. Don't expose that port.
- Anyone with access to your computer, database volume or backups can read your
  data.
