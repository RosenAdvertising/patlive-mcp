# Security policy

## Reporting a problem

Use the repository's private security advisory channel when enabled. Otherwise contact the maintainers privately through [Rosen Advertising](https://rosenadvertising.com/) to arrange a secure exchange. Keep sensitive details out of public issues. Include the affected version, transport, expected behavior and a minimal synthetic reproduction. Remove credentials, record identifiers, request and response bodies, and signed links.

## Running the server

Use the latest reviewed version with a least-privileged account. Limit local environment file permissions to the operator. Rotate exposed credentials with PATLive, restart the server and review activity for unexpected changes.

The server sends queries and updates to PATLive over HTTPS using the configured account. It masks returned `authToken` fields in token verification. Restrict access to caller details and recordings.

The three writes require `confirm=true`. Check the requested IDs and target state. A batch may change up to 100 calls. Availability applies across mailboxes. Reviewed does not mean that someone called back.

Prefer stdio. HTTP mode has no authentication or TLS and grants reachable clients access to writes. Keep the listener private behind authenticated TLS if remote access is necessary. Restrict accepted Host and Origin values. Disable verbose request logs and secure any retained output.
