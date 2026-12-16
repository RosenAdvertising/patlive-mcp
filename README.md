<p align="center"><a href="https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=patlive-mcp"><img src="https://image.rosenadvertising.com/datalink/readme-banner-v2.png" alt="DataLink by Rosen Advertising. Ask about hosting." width="100%"></a></p>

# PATLive MCP server

This Model Context Protocol (MCP) server helps intake staff work with PATLive answering-service records.

Count new and reviewed calls in a mailbox. `instance_id` is a PATLive mailbox ID. Run `list_instances(limit=100)` first to find the IDs of your mailboxes.

MCP tool call (your MCP client sends this; it isn't a standalone Python script)

```python
count_calls(instance_id="30418")
```

Example response

```json
{
  "counts": {
    "New": 2,
    "Reviewed": 5
  }
}
```

`Reviewed` is a PATLive workflow status, not a record that anyone returned the call.

## What it does

- Review new calls and identify missing information before assigning follow-up.
- Retrieve a specific voicemail for an authorized review.
- Change call status or account-wide availability after checking the target.

## Scope and limits

**11 tools** (8 read-only, 3 write) · **3 prompts** · **4 resources**

Your PATLive account needs API access. The server cannot place calls, change credentials, delete records or sort the call log remotely. PATLive documents no separate test environment or fixed request quota. Writes affect the configured account.

`list_calls` starts at `page=1` and returns one page at a time (default `limit` 20, maximum 100). The voicemail, transfer and form filters combine with OR. Excluding junk also excludes hang-ups.

Keep the same filters on each page. A short or empty page usually marks the end, but PATLive may repeat the final page. If IDs repeat, stop paging and count each ID only once. An interrupted search may omit calls. Call records can lack fields or time zone information.

Mailbox and availability lists have no next page. Their local `limit` defaults to 100, which is also the maximum. `truncated: true` means the server omitted entries beyond the selected `limit`.

Version 0.2.0 targets MCP 2026-07-28 with the Python SDK `mcp>=2.3,<3`. Stdio is the default transport.

## Install

Use Python 3.11 or newer and [uv](https://docs.astral.sh/uv/). Clone the repository and install the locked dependencies.

```sh
git clone https://github.com/RosenAdvertising/patlive-mcp.git
cd patlive-mcp
uv sync --locked
cp -n .env.example .env && chmod 600 .env
```

Replace the placeholders in `.env` before starting. The server reads the process environment. The launch commands use `uv` to load the file.

This server doesn't create tokens. Create one outside it with PATLive API v2's token request, `POST /v2/tokens/`, which needs a PATLive plan with API access. If you don't have PATLive's API v2 reference, ask PATLive for it. Only the resulting token goes in `.env`. The API base is fixed to `https://api.patlive.com/v2/`.

| Variable | Required | Source and purpose |
| --- | --- | --- |
| `PATLIVE_AUTH_TOKEN` | Yes | Non-expiring account token issued by PATLive. Keep it in a secret store. |

## Connect a client

Replace both absolute paths with your checkout and private environment file paths. Restart the client after saving the configuration.

### Claude Desktop

Add this entry to `claude_desktop_config.json`.

```json
{
  "mcpServers": {
    "patlive": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/patlive-mcp",
        "--env-file",
        "/absolute/path/to/patlive-mcp/.env",
        "patlive-mcp"
      ]
    }
  }
}
```

### Claude Code

```sh
claude mcp add patlive -- uv run --locked --directory "/absolute/path/to/patlive-mcp" --env-file "/absolute/path/to/patlive-mcp/.env" patlive-mcp
```

### Cursor

Use this configuration in `~/.cursor/mcp.json`.

```json
{
  "mcpServers": {
    "patlive": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/patlive-mcp",
        "--env-file",
        "/absolute/path/to/patlive-mcp/.env",
        "patlive-mcp"
      ]
    }
  }
}
```

### Codex

Add the following to `~/.codex/config.toml`.

```toml
[mcp_servers.patlive]
command = "uv"
args = ["run", "--locked", "--directory", "/absolute/path/to/patlive-mcp", "--env-file", "/absolute/path/to/patlive-mcp/.env", "patlive-mcp"]
```

## Verify

Run these tests from the repository root to check MCP discovery for all 11 tools without contacting PATLive.

```sh
uv run --locked pytest -q
```

Run `verify_token()` in your client to check PATLive access. A valid token returns `verified: true`. Use `list_instances(limit=100)` to find your mailbox IDs.

## Tools

<!-- tools:start -->
| Tool | What it does |
| --- | --- |
| `list_calls` | Searches one mailbox's calls and returns one page of detailed records (`GET /v2/calls/`). `limit` defaults to 20 and is capped at PATLive's documented maximum of 100. |
| `get_call` | Retrieves every available detail for a call (`GET /v2/calls/{callId}/`). Fields may be sparse. |
| `get_voicemail_audio` | Downloads a voicemail recording (`GET /v2/voicemails/{voicemailId}/audio/`). The result contains the content type, byte count and base64 audio. |
| `list_instances` | Lists the mailboxes available to the account (`GET /v2/instances/`). Returns at most `limit` records locally (default 100). PATLive documents no endpoint pagination. |
| `count_calls` | Counts new and reviewed calls in one mailbox (`GET /v2/calls/count/`). |
| `get_current_user` | Shows the signed-in user and their current availability (`GET /v2/users/`). `userStatus` can be null. |
| `list_user_statuses` | Lists the valid availability choices for the signed-in user (`GET /v2/userstatuses/`). Use before changing availability. |
| `verify_token` | Checks the configured token and shows the account it can access (`GET /v2/tokens/`). Any `authToken` returned by PATLive is redacted from tool output. |
| `set_call_status` | Sets one call's workflow status to New or Reviewed (`PATCH /v2/calls/{callId}/`). Requires `confirm=true`. |
| `batch_set_call_status` | Sets the workflow status of several calls (`PATCH /v2/calls/batch/`). Requires `confirm=true`. Accepts up to 100 status changes per request. |
| `set_current_user_status` | Changes your availability on every mailbox (`PATCH /v2/users/`). Requires `confirm=true`. |
<!-- tools:end -->

## Prompts

<!-- prompts:start -->
| Prompt | Inputs | Outcome |
| --- | --- | --- |
| `triage_calls` | `instance_id` | Prioritize new calls and identify missing follow-up details. |
| `review_voicemail` | `instance_id` | Build a mailbox handoff without exporting recordings. |
| `check_availability` | None | Compare the current state to available choices and check an approved change. |
<!-- prompts:end -->

## Resources

<!-- resources:start -->
| Resource | Purpose |
| --- | --- |
| `patlive://capabilities` | Available tools, operations and pagination details in JSON. |
| `patlive://guide/workflows` | Lookup steps and examples. |
| `patlive://reference/workflows` | Call filters, repeated pages, status labels and missing data. |
| `patlive://reference/safety` | Account requirements, operation effects, retries and error recovery. |
<!-- resources:end -->

## Safety

The three writes require `confirm=true`. Before approving a change, check the IDs and the new status. A batch can change up to 100 calls. Availability changes apply across mailboxes.

Tool annotations describe what each operation does. The MCP host handles approvals, and PATLive controls account permissions. Returned text can include untrusted input.

### HTTP mode

**Anyone who can reach the port can read private records and run write tools with the server's credentials.** There is no built-in client authentication or TLS. Keep the loopback default. For remote use, restrict the network and require an authenticated TLS front end. Host and Origin checks protect against DNS rebinding and do not authenticate clients.

```sh
PATLIVE_MCP_TRANSPORT=streamable-http uv run --locked --env-file .env patlive-mcp
```

Point a Streamable HTTP client at `http://127.0.0.1:8080/mcp`. Modern requests are stateless POSTs. Legacy clients may hold an event stream open. Configure proxy timeouts accordingly.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PATLIVE_MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` (case-insensitive). An empty value selects `stdio`. |
| `PATLIVE_MCP_HOST` | `127.0.0.1` | Bind address. An empty value selects `127.0.0.1`. `127.0.0.1`, `localhost` and `::1` use the SDK's built-in Host and Origin checks. Any other value requires `PATLIVE_MCP_ALLOWED_HOSTS`. Matching is exact and case-sensitive. |
| `PORT` | `8080` | Port. Must be an integer. A non-integer or empty value stops the process. |
| `PATLIVE_MCP_ALLOWED_HOSTS` | unset | Comma-separated `Host` header values accepted on a non-loopback bind, such as `mcp.example.com` or `mcp.example.com:*`. |
| `PATLIVE_MCP_ALLOWED_ORIGINS` | unset | Comma-separated `Origin` values accepted on a non-loopback bind, such as `https://client.example.com`. Requests without an `Origin` header are accepted. |

## Security and privacy

The server sends queries and updates to PATLive over HTTPS using the configured account. It masks returned `authToken` fields in token verification. Restrict access to caller details and recordings. Error messages omit raw response bodies and credentials. Avoid HTTP debug tracing. See [SECURITY.md](SECURITY.md) for private reporting.

## Troubleshooting

- **Authentication or permission error.** Check the assigned account, credentials and access to the target record.
- **Missing server.** Verify both absolute paths, the uv executable and the client configuration. Restart the client.
- **Rate or timeout error.** Each confirmed PATCH is sent once. Read the current state before repeating a change. Only GET reads retry on HTTP 429, 5xx, timeouts or network errors. The server retries up to three times using Retry-After or exponential backoff starting at 0.5 seconds with an eight-second cap. The timeout is 30 seconds per phase. After a rate error, wait at least a minute.
- **Unexpected JSON token.** Keep startup messages and wrapper output off stdout. Inspect stderr for missing settings.
- **HTTP connection refused.** Check the transport setting, port and `/mcp` path. Check allowed hosts and origins if a request is rejected.

## Development

```sh
uv lock --check
uv run --locked pytest -q
uv run --locked ruff check .
```

The suite tests stdio and Streamable HTTP with mocked PATLive responses. It needs no live account. For bug reports, include steps to reproduce the problem using fictional caller data. See the [changelog](CHANGELOG.md).

## License

[MIT](LICENSE)

Built and maintained by [Rosen Advertising](https://rosenadvertising.com/).<br>
Ask about hosting with [DataLink](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-footer&utm_campaign=patlive-mcp).
