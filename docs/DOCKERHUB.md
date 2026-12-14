# Vyomi: the local cloud simulator for AI agents

**Sovereign Cloud for AI Runtime.** Vyomi simulates the AWS, Azure and Google Cloud building blocks AI agents need, so you can build and test without a real cloud account or a cloud bill. Your code keeps using the standard SDKs.

[Website](https://vyomi.cloud) · [Source](https://github.com/vyomi-cloud/appliance) · [Docs](https://vyomi.cloud/docs) · [Pricing](https://vyomi.cloud/pricing)

## Quick start

```bash
docker run --rm -p 9000:9000 vyomi/appliance:latest
```

```bash
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1
export AWS_ENDPOINT_URL=http://localhost:9000

aws s3 mb s3://my-bucket
aws sqs create-queue --queue-name my-queue
aws secretsmanager create-secret --name my-secret --secret-string hello
```

The image is headless: it serves the API, SDK and CLI endpoints, and has no web console. These three services work on the Free plan. Others depend on your plan (DynamoDB, for example, needs Max): see [pricing](https://vyomi.cloud/pricing).

## Other ways to use Vyomi

| | What it is | Plan |
|---|---|---|
| **[Vyomi Nano](https://vyomi.cloud/nano)** | The simulator in your browser, with AWS, Azure and Google Cloud consoles. Nothing to install; sign-in needed. | Free to start |
| **[Vyomi Mesh](https://vyomi.cloud/mesh)** | Real compute and open models behind Bedrock, Azure AI and Vertex calls, in a Codespace in your own GitHub account. | Pro and Max |
| **`vyomi/appliance` image** | The headless API for your SDKs, CLIs and CI. | By plan |

## Tags

| Tag | What it is |
|---|---|
| `latest` | Latest release |
| `4.1.5`, `4.1.4`, … | A fixed version; pin one in CI |

Built for `linux/amd64` and `linux/arm64`. Also published to `ghcr.io/vyomi-cloud/appliance`. Health check: `GET /healthz`.

## Support and license

[Issues](https://github.com/vyomi-cloud/appliance/issues) · [Discussions](https://github.com/vyomi-cloud/appliance/discussions) · support@vyomi.cloud

Business Source License 1.1 with an Additional Use Grant: see [LICENSE](https://github.com/vyomi-cloud/appliance/blob/main/LICENSE).
