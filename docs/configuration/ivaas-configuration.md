# Configuring IVaaS

## API

`API_VERSION` controls the program-facing API's URL prefix and the version advertised by its
generated OpenAPI document. It defaults to `v1`, which exposes API endpoints under `/api/v1`.

### Authentication

Program-facing routes use OAuth2 machine authentication by default; `/api/health` is public.
Every environment uses the same signed-access-token verification path. Configure:

- `AUTH_ISSUER`: exact issuer required in access tokens.
- `AUTH_JWKS_URL`: endpoint from which IVaaS retrieves the issuer's public signing keys.
- `AUTH_TOKEN_URL`: client-credentials token endpoint advertised in generated OpenAPI.
- `AUTH_REQUIRED_SCOPE`: scope required by program-facing operations; defaults to
  `ivaas/income.verify`.
- `AUTH_CLIENT_PROGRAM_MAP`: JSON object mapping verified OAuth client IDs to IVaaS program IDs.
- `AUTH_JWKS_CACHE_SECONDS`: local JWKS document cache lifetime; defaults to 300 seconds.
- `AUTH_JWKS_TIMEOUT_SECONDS`: JWKS request timeout; defaults to five seconds.
- `DEPLOYMENT_ENVIRONMENT`: environment name returned by `/api/v1/test-connection`.

IVaaS accepts only RS256 access tokens with the configured issuer, a future expiration, an
`access` token use, the required scope, and a client ID present in `AUTH_CLIENT_PROGRAM_MAP`.
It validates tokens using public signing keys and never needs consuming programs' client secrets.
Both JWKS duration settings must be greater than zero, and the client-to-program map must contain at
least one entry. Invalid authentication configuration fails application startup rather than
falling back to unauthenticated behavior.

The client-to-program map is deployment-time onboarding configuration. Adding or changing an entry
requires deploying or restarting IVaaS; there is currently no runtime onboarding API or durable
onboarding store.

For local development, `make run` and `make up` start a containerized OAuth/JWKS server. The committed
local settings point IVaaS and the Postman collection at that server, so local requests exercise
the same signed-token verification path without AWS credentials or an external identity provider.

## Adapters

Adapters encapsulate their data-source logic and are configured as Django applications. An adapter
may fetch income from an external API, accept provider webhooks, expose program-facing routes, or
combine those behaviors.

### Generating API keys

After `make setup`, run `make api-key` from the IVaaS repository root. It
prints a random UUIDv4 as 32 lowercase hexadecimal characters without
hyphens. Check an adapter's requirements before
using this format. Generate a separate key for each integration and
environment.

Manually copy each key into your team's secret store with its purpose,
environment, and creation date, then confirm that the saved value can be
retrieved. Terminal scrollback may retain the key; handle it as a secret and
clear it according to your team's policy. Never commit a key or put it in a
ticket or command argument. Sharing a key with a partner is a separate manual
step through an approved secure channel.

### Adapter development

#### Source code location and visibility

Adapter development can take place wherever source-code constraints allow.

If an adapter can be used by multiple jurisdictions (i.e. commercial or federal data sources), it can be housed in this repository or in a separate public repository. [TODO: Exact details of standards & processes pending Equifax adapter as an example]

The source code for jurisdiction-specific adapters (e.g. a state unemployment insurance database) can be hosted publicly or privately.

Privately hosted adapter code _will_ complicate build pipelines and development processes due to the inherent access restrictions. This approach is suitable for adapters with private source code, even if an IVaaS installation/implementation is public, since the adapter wheels are .gitignored.

### Registration and configuration

Enabled adapters join Django's application registry and expose their own URL configuration.
Adapters still served by the central income-verification endpoint use the temporary `class`
declaration described below.

#### Best practices

Adapters may share authentication, error handling, request context, and logging fields through the
published `ivaas_core.api` module, and resilience through `ivaas_core.resilience`. Configuration is
validated during Django startup, so that validation should remain cheap and offline. App-owned
endpoints validate their own configuration; the central registry validates temporary `class`
declarations.

[//]: # (TODO: update docs after example adapter refactor)
The [example adapter](../../income-verification-api/packages/adapters/example) ...TODO...
The [example webhook adapter](../../income-verification-api/packages/adapters/example-webhook) shows a
complete app-owned API with program-facing and inbound routes.

For local development, `make dev-adapters` installs each package under
`$(ADAPTERS_CHECKOUT)/adapters/` as editable, using the same constraints as wheel installation.
Set `ADAPTERS_CHECKOUT` in the Makefile or on the `make` command line; `make sync` restores wheels.

#### Installation

Adapter code that is ready to be registered, tested, and deployed can be installed as follows:

1. If the adapter is publicly published or part of the IVaaS public adapters, simply include it as a project dependency.
   Otherwise, ensure the custom/private adapter's built wheel is dropped into the "landing-zone", [custom-adapters/wheels](../../income-verification-api/custom-adapters/wheels)
2. Configure the adapter under `ADAPTERS` in
   [settings.py](../../income-verification-api/config/settings.py). See
   [adapter configuration](#configuration) below.
3. For custom/private adapters, `make adapters-install` will install the adapter into the IVaaS virtual environment. The default docker build performs this step automatically.

On application startup, IVaaS adds each enabled adapter to Django's application registry, includes
its `urls` module under `/api/`, and routes its package logs through the structured application
handler.

Adapters with endpoints own their routes below `/api/`, following
`/api/<adapter>/<version>/<route>`. Adapter versions do not follow `API_VERSION`.

#### Configuration

Every adapter is declared as one entry under `ADAPTERS` in [settings.py](../../income-verification-api/config/settings.py).
The entry's key is its Django application module path.
Values that vary by environment should come from environment variables, following the pattern `<ADAPTER>_<SETTING>`, with a sensible default in settings.

```python
ADAPTERS = {
    "example_adapter": {
        "class": "example_adapter.ExampleAdapter",
        "enabled": env.bool("EXAMPLE_ADAPTER_ENABLED", default=False),
        "config": {
            "timeout_seconds": env.int("EXAMPLE_TIMEOUT_SECONDS", default=5),
        },
        "retry_policy": {
            "max_attempts": env.int("EXAMPLE_RETRY_POLICY_MAX_ATTEMPTS", default=3),
            "backoff": {
                "strategy": "exponential",
                "initial_seconds": env.float("EXAMPLE_RETRY_POLICY_BACKOFF_INITIAL_SECONDS", default=0.5),
                "max_seconds": env.float("EXAMPLE_RETRY_POLICY_BACKOFF_MAX_SECONDS", default=5),
            },
        },
        "circuit_breaker": {
            "failure_threshold": env.int("EXAMPLE_CIRCUIT_BREAKER_FAILURE_THRESHOLD", default=5),
            "reset_timeout_seconds": env.float("EXAMPLE_CIRCUIT_BREAKER_RESET_TIMEOUT_SECONDS", default=30),
        },
    },
    "example_webhook_adapter": {
        "enabled": env.bool("EXAMPLE_WEBHOOK_ADAPTER_ENABLED", default=False),
        "config": {
            "api_key": env("EXAMPLE_WEBHOOK_API_KEY", default=None),
        },
    },
}
```

`enabled` is a universal setting key. Each adapter defines and validates the rest of its configuration.

##### `class`

[//]: # (TODO: Once removed, remove these docs)
Temporary compatibility for adapters still served by the central income-verification endpoint.
The class must implement
[`IncomeSourceAdapter`](../../income-verification-api/packages/ivaas-core/src/ivaas_core/adapter.py)
and must be importable from the installed package. App-owned endpoints omit this key.

This key goes away with the central endpoint and its registry.

##### `enabled`

Whether IVaaS loads the adapter. Disabled adapters are not imported and do not require secrets.

[//]: # (TODO: Once removed, remove this note)
Temporary `class` entries still validate their retry and breaker policies while disabled.

##### `config`

Adapter-owned settings. IVaaS treats these as opaque. 

[//]: # (TODO: Once removed, remove this note)
For a temporary `class` entry, the
central registry passes these values to the adapter constructor as keyword arguments.
For those entries, a `None` value means a required environment variable was not set; IVaaS refuses
to start when that adapter is enabled.

##### `retry_policy`

Adapters using `ivaas_core.resilience.Resilience` declare both `retry_policy` and
`circuit_breaker`.

Set to `None` to disable retries for the adapter. Otherwise, provide:

| Key            | Purpose                                                                               |
| -------------- | ------------------------------------------------------------------------------------- |
| `max_attempts` | Total maximum allowable call attempts for a single request, counting the first.       |
| `backoff`      | The pause between attempts. Following either a fixed or exponential backoff strategy. |

Backoff shapes:

| `strategy`    | Keys                             | Behavior                                                                                                |
| ------------- | -------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `fixed`       | `seconds`                        | The same pause before every retry.                                                                      |
| `exponential` | `initial_seconds`, `max_seconds` | The pause doubles after each retry, plus a small random amount (jitter), never exceeding `max_seconds`. |

##### `circuit_breaker`

Protects IVaaS and the data source when the source is down. Each retry attempt that times out or cannot reach the source counts as a failure; a success resets the count. After `failure_threshold` consecutive failures the breaker opens, and every call to that adapter fails immediately, without contacting the source, until `reset_timeout_seconds` have passed. The next call is then allowed through as a trial: success closes the breaker, failure opens it for another reset period.

Set to `None` to disable the breaker for the adapter. Otherwise provide:

| Key                     | Purpose                                                                                                                                                                            |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `failure_threshold`     | Number of _consecutive_ failures that open the breaker. It is recommended to keep it above `max_attempts` so that one request's own retries cannot open the circuit breaker alone. |
| `reset_timeout_seconds` | How long the breaker stays open before allowing a trial call.                                                                                                                      |

Every failed attempt and every breaker trip is logged with the adapter's name and the underlying cause.

> [!NOTE]
> The worst-case time a single request can spend on one adapter is roughly `max_attempts` multiplied by the maximum time the adapter's routine takes, plus the backoffs in between. Size `max_attempts` and the adapter's performance together with that ceiling in mind.
