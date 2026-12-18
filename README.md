# openssbd.github.io

SSBD Portal and Service Status

## Portal

The Jekyll portal home page reads the latest monitoring report from the
[`status` branch](https://raw.githubusercontent.com/openssbd/openssbd.github.io/status/status.json).
It displays external connectivity observations and treats reports older than
90 minutes as unknown. Edit the portal copy in [`index.md`](index.md) and the
manual service announcement in [`_includes/announcement.md`](_includes/announcement.md).

### SSBD:repository FAQ

- `/faq/` serves the English FAQ from [`faq/index.md`](faq/index.md).
- `/faq/ja/` serves the Japanese FAQ from [`faq/ja/index.md`](faq/ja/index.md).

Both pages use the shared `page` layout and set their language in YAML front
matter. The portal home page and data submission page link to both versions.
Each FAQ has a language switch and a table of contents for its section headings.
When changing a section heading, update its table of contents link and verify
the generated anchor in the local build.

### Local preview

Install Ruby 3.3 and Bundler, then run these commands from the repository root.

```bash
bundle install
bundle exec jekyll serve
```

Open [the local portal](http://localhost:4000/). To build the site without
starting a server, run `bundle exec jekyll build`. The generated site is in
`_site/`. The status panel uses the public endpoint during local preview.

### GitHub Pages setup

When ready to publish, open **Settings → Pages** and choose **Deploy from a
branch**, then select **main** and **/(root)** as the publishing source. Portal
builds use `main`, and monitoring reports continue to be published separately
to `status`. [GitHub Pages publishing setup](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

## Service connectivity monitoring

The checker makes an HTTP GET request for each configured service. It follows HTTP
and HTTPS redirects, verifies TLS certificates, and discards response bodies.

### Run locally

Use Python 3.9 or later, curl 7.70.0 or later on your `PATH`, and PyYAML. Install
the Python dependency and run the checker from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 scripts/check_services.py \
    --config config/services.yml \
    --output status.json \
    --observer local
```

Choose an observer identifier that describes where the check ran. The output
directory must already exist.

### Configuration

Add one entry per service to the `services` list in
[`config/services.yml`](config/services.yml). Each entry requires these fields.

| Field | Meaning |
| --- | --- |
| `id` | Unique, stable service identifier |
| `name` | Service display name |
| `url` | Absolute HTTP or HTTPS URL |
| `expected_status` | Expected final HTTP status, as an integer from 100 to 599 |
| `connect_timeout` | Connection timeout in seconds, including DNS and TCP/TLS setup |
| `timeout` | Overall per-service timeout in seconds, including redirects |

Timeouts must be finite numbers of at least 0.001 seconds.

### JSON output

The report includes `schema_version` (currently `1`), `observed_at` (the time the
checks began, in UTC ISO 8601), `observer`, and a `services` array in configuration
order. Each service object contains these fields.

| Fields | Meaning |
| --- | --- |
| `id`, `name`, `url` | Service identity and configured URL |
| `status` | `reachable`, `degraded`, `unreachable`, or `unknown` |
| `http_status` | Last HTTP status curl observed, or `null` if absent |
| `dns_lookup_seconds`, `tcp_connect_seconds`, `tls_handshake_seconds`, `total_seconds` | Elapsed times reported by curl |
| `remote_ip` | Remote address reported by curl, or `null` if unavailable |
| `curl_exit_code`, `curl_error` | Curl's process exit code and error message, with `null` for an absent message |

The timings are curl's elapsed measurements from the start of the transfer
through each milestone. Curl can accumulate timings across redirects, and a phase
with no measurement can be zero. [curl write-out variables](https://curl.se/docs/manpage.html#-w)

| Status | Meaning |
| --- | --- |
| `reachable` | The transfer completed with the expected HTTP status. |
| `degraded` | The transfer completed with a different HTTP status. |
| `unreachable` | Curl hit a connectivity, timeout, or TLS verification error. |
| `unknown` | Curl could not complete a usable observation, for example because of a redirect loop. |

Service outcomes are recorded in the report and the checker exits with code 0.
Invalid configuration, unexpected curl failures, and output errors cause a
non-zero exit code.

### GitHub Actions

**Check SSBD services** is scheduled every 30 minutes, at minutes 07 and 37 of
each hour (UTC). GitHub Actions may delay scheduled runs.
[GitHub Actions scheduling](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

To run it manually, open the repository's **Actions** tab, select
**Check SSBD services**, then choose **Run workflow**. Both triggers use the
observer `github-actions`, print the JSON in the **Display observation** step,
and attach `status.json` in the **status** artifact on the run summary.

The `main` branch holds the source code and portal content. The separate orphan
`status` branch contains only the generated `status.json`. The workflow
creates that branch on first publication and appends later reports with
fast-forward pushes using the built-in `GITHUB_TOKEN` and `contents: write`
permission.

Workflow runs queue so only one run can publish at a time. Reports that include
unreachable services are published. If the checker exits with an error, the
previous report stays published.

After the first successful publication, the latest report is available at the
[public JSON endpoint](https://raw.githubusercontent.com/openssbd/openssbd.github.io/status/status.json).

### Tests

Run the unit tests from the repository root with the same Python environment.
The tests mock curl subprocess execution.

```bash
python3 -m unittest discover -s tests -v
```
