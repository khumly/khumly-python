# Security

## Report a problem privately

If you find a security problem in this repository, the Khumly SDKs, the Khumly MCP connector, the Agent API or Khumly's
MCP server, please report it privately:

- **Email:** hello@khumly.com, with "Security" in the subject

Please do not open a public issue, pull request or discussion about it.

Tell us what you found, how to reproduce it, and what an attacker could do with it. Do not include real keys,
passwords or other people's data. We will reply as soon as we can, keep you updated while we fix it, and credit you if
you wish.

## In scope

- The code in this repository
- The `khumly` (Python), `@khumly/agent` (TypeScript / JavaScript) and `@khumly/mcp` packages
- `https://agent.khumly.com/v1` (the Agent API)
- `https://mcp.khumly.com` (the MCP server)

## Please do not

- access, change or delete data that is not yours;
- run tests that could degrade the service for others (load tests, spam, high-volume automated scanning);
- use social engineering or physical attacks.

## A key leaked?

Revoke it at once at [my.khumly.com/developers](https://my.khumly.com/developers) ("API and SDK"): it stops working
within a minute. Then create a new key and deploy it. Never commit a key to a repository.
