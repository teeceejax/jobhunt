# jobHunt

![Shortlist of ranked job matches with application stages](docs/images/matches.jpg)

A job search tool you run on your own computer. It watches company job boards
directly, ranks open roles against your profile, tracks your applications, and
shows you where you already know someone.

- **Straight from the source.** Reads the public job feeds behind Greenhouse,
  Lever, Ashby and Workday careers sites.
- **Notices what changes.** New roles are flagged, roles that leave a feed are
  marked closed, and reposted roles are labelled.
- **Ranked for you.** Open roles are scored on how well they match your skills and experience, not their job title.
- **Your network.** Add people you know (or import your LinkedIn connections) and
  get a draft referral request for matching roles.
- **Private.** Your profile, contacts and tracker live in your own database.

Status: early release (0.1). Expect rough edges.

## Install

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/)
(Windows, macOS) or Docker Engine with Compose 2.24 or newer (Linux).

1. Download this project (**Code → Download ZIP**, then unzip it, or `git clone` it).
2. Open a terminal in the project folder and run:

   ```bash
   docker compose up -d --build
   ```

3. Open <http://localhost:8080>.

The first start fetches roles from 20 starter companies, which takes a few
minutes. After that it checks again every three hours while it's running.

## Use it

1. **Profile**: enter your skills and years of experience, or start from your resume.
2. **Companies**: paste a careers page address to track more companies. The
   starter list leans towards tech, so remove what you don't want.

   ![Companies page listing tracked job boards](docs/images/companies.jpg)

3. **My matches**: your ranked shortlist. Set a stage to track an application.
4. **Contacts**: add people you know. Roles at their companies are flagged, and
   **Draft intro** copies a message for you to edit and send. jobHunt never
   contacts anyone for you.

| To | Run |
|---|---|
| Stop | `docker compose down` |
| Update | get the new version, then `docker compose up -d --build` |
| See logs | `docker compose logs -f app` |
| Back up | `docker compose exec -T db pg_dump -U postgres jobhunt > backup.sql` |
| Delete everything, including your data | `docker compose down -v` |

## Settings

Everything works without configuration. To change something, copy
`.env.example` to `.env`, uncomment the lines you need, and run
`docker compose up -d` again.

**Alerts.** By default alerts appear in the logs. Set `NOTIFY_CHANNEL=email`
(with `SMTP_URL`) or `NOTIFY_CHANNEL=slack` (with `SLACK_WEBHOOK_URL`) to receive
them. The first check of a company sets a baseline; only roles that appear later
raise alerts.

**Port already in use?** Set `JOBHUNT_PORT` or `JOBHUNT_DB_PORT`.

### Using it from another device

jobHunt is built for one person and only accepts connections from your own
computer. It has no user accounts. If you open it to a network:

1. set `JOBHUNT_TOKEN` to a long random password (your browser will ask for it;
   any username works);
2. put it behind HTTPS, for example with a reverse proxy or a private VPN;
3. set `PUBLIC_BASE_URL` to the address you'll use;
4. remove `JOBHUNT_ALLOW_UNAUTHENTICATED` and change the published port in
   `docker-compose.yml`.

## Privacy

- jobHunt has no telemetry and no hosted service.
- It makes network requests to the job boards you track and to careers pages you
  ask it to look up. Alerts go to your email or Slack only if you configure that.
  The GitHub importer calls the GitHub API only when you run it.
- Uploaded resumes and LinkedIn files are read and not stored.
- Contacts are other people's personal data. Keep them to what you need, and
  never commit exports or backups to a public repository.

## Command line

Inside Docker, prefix commands with `docker compose exec app`, for example
`docker compose exec app jobhunt boards`.

| Command | Purpose |
|---|---|
| `jobhunt boards` | list tracked companies and any errors |
| `jobhunt detect-board <careers-url> [--add]` | find a company's job board |
| `jobhunt add-company <name> <provider> <slug>` | add a Greenhouse, Lever or Ashby board |
| `jobhunt add-workday <name> <careers-url>` | add a Workday board |
| `jobhunt add-search <name> [--skills ..] [--industry ..] [--category ..]` | track a [freehire](https://freehire.me) search by skill, industry or role type, not by company |
| `jobhunt remove-company <slug>` | stop tracking a company |
| `jobhunt sync [--only <slug>] [--dispatch]` | check for new and closed roles now |
| `jobhunt matches` | print your shortlist |
| `jobhunt add-contact <name> --company <company>` | add a contact |
| `jobhunt import-csv <file>` | import `name,email,company,relationship` rows |
| `jobhunt import-linkedin <Connections.csv> [--commit]` | import LinkedIn connections |
| `jobhunt import-email <mbox-or-folder> [--commit]` | suggest contacts from an email archive |
| `jobhunt import-github --repos owner/repo [--commit]` | suggest contacts from repo contributors |
| `jobhunt parse-resume <file>` | preview what a resume import would extract |
| `jobhunt dispatch-alerts` | send queued alerts |
| `jobhunt stats` | counts |

Importers preview by default and save only with `--commit`. Files must be visible
inside the container (`docker compose cp <file> app:/data/`).

## How it works

```
public job feeds ──▶ sync ──▶ PostgreSQL + pgvector ──▶ web app / CLI
                       │
                       └──▶ new matches ──▶ alerts (log, email, Slack)
```

- A role missing from a complete feed is marked closed. If a feed returns far
  fewer roles than before, or is capped, nothing is closed.
- Only roles scoring 90% or more are shown or alerted (`MATCH_MIN_SCORE`, default 0.90).
  That means naming most of your skills at your level; lower it to see more.
- The score is `0.70 × skill coverage + 0.25 × experience fit + 0.05 × text similarity`.
  Skill coverage is how many of your skills the role mentions (a full score at 8).
  Experience fit compares your years of experience with the role's level, and is
  neutral when either is unknown (so such a role tops out near 83%). The job title
  is not scored. Similarity is only a tiebreaker: it is based on shared words, not
  meaning, so it is weak. To use a language
  model, replace `Embedder` in `src/jobhunt/embedding.py`.

### Known limitations

- Salary, remote status and tags are extracted heuristically and can be wrong.
  Check the original posting.
- Matching ignores location and salary; use the filters on the Jobs page.
- Large Workday boards are capped (`WORKDAY_MAX_JOBS`, default 200), and capped
  boards never have roles marked closed.
- Job feeds belong to their providers and can change or disappear. The Workday
  endpoint in particular is not a documented public API. Poll politely and follow
  each site's terms.
- There are no database migrations yet. Check release notes before updating.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
