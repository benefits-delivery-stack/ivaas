![](docs/images/BTF-round-nodes-green.png)

# Income Verification as a Service (IVaaS) Application

[![tests](https://github.com/coloradodigitalservice/ivaas/actions/workflows/qa-main.yaml/badge.svg)](https://github.com/coloradodigitalservice/ivaas/actions/workflows/qa-main.yaml) | [![dependencies](https://github.com/coloradodigitalservice/ivaas/actions/workflows/dependabot/update-graph/badge.svg)](https://github.com/coloradodigitalservice/ivaas/actions/workflows/dependabot/update-graph) | ![license](https://img.shields.io/github/license/coloradodigitalservice/ivaas)

This is IVaaS, a customizable platform for income verification. It is designed for direct use by government entities, with no need to fork. By combining this codebase with your own configuration files, the application can run on your preferred infrastructure.

Income data sources are selected via configuration, allowing you to connect to the specific set of sources used by your jurisdiction. Data source adapters with multi-state reusability are distributed along with the codebase, and custom adapters for local sources can be loaded during deployment.

The MVP will contain adapters for:
- Equifax - Instant Client Insights for Eligibility (v3)
- Digital Public Works - Verify My Income

This project began as a collaboration between the State of Colorado and the Benefits Transformation Fund.

## Principles

- **Reusability** - The codebase should be usable by any state. IVaaS should be deployable with no need to customize the code. States can select and enforce their preferences through infrastructure configuration files
- **Program choice** - Consult one data source or all of them. Incorporate data calls into your processes as fits your business needs. IVaaS should provide flexibility rather than mandating a specific approach
- **Ease of change** - Programs can switch providers in a few lines of code. For the central service, adding or removing providers from the menu is accomplished through configuration with no need for custom development. IVaaS should prevent provider lock-in for both programs and states
- **Transparency** - Get insight into usage and budgets across programs. IVaaS should provide metrics that allow programs and states to make informed decisions

## Roadmap

- [x] Core API with adapter logic
- [ ] Equifax - Instant Client Insights for Eligibility (v3)
- [ ] Adapter for Verify My Income
- [x] Support for custom adapters
- [ ] Usage metrics
- [ ] Customization via configuration files to select the active data providers
- [ ] More adapters for additional data providers (tell us what you want!)

## Configuration

For IVaaS configuration, including API key generation, see [ivaas-configuration](docs/configuration/ivaas-configuration.md).

## Development

For local development, see [ivaas-development](docs/development/ivaas-development.md) documentation.
