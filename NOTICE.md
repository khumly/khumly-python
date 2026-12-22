# Notice

## What the MIT licence covers

The [MIT licence](LICENSE) (Copyright (c) 2026 Khumly) covers the files in this repository: the `khumly` Python package: its source, tests and documentation. You may use,
copy, change and share them under that licence.

## What it does not cover

The `khumly` Python SDK is a client: it talks to services that Khumly runs. Those services are not open source, and the MIT licence
of this repository does not cover them:

- the Khumly service and your Khumly account (khumly.com, my.khumly.com);
- the Khumly Agent API (`agent.khumly.com`) and Khumly's other APIs (`api.khumly.com`);
- Khumly's hosted MCP server (`mcp.khumly.com`) and its tools;
- the plugin library index, the marketplace and the data they return;
- the AI models, assistants and studios that Khumly offers;
- the Khumly name, logo and brand (see [TRADEMARKS.md](TRADEMARKS.md)).

You use them under Khumly's terms of use, [khumly.com/terms](https://khumly.com/terms), and its privacy policy,
[khumly.com/privacy](https://khumly.com/privacy). An API key acts as its owner and spends the owner's credits.

## Third-party software

Nothing from third parties is bundled in this repository. The package has **no runtime dependencies**: it uses only
the Python standard library. Building it uses `hatchling` (MIT) at build time only; it is not part of the package
you install.
