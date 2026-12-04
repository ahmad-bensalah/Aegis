# Azure deployment

> None of this has been run yet. The project had no Azure subscription during Parts 1 and 2.
> The code and template follow the current SDK and service documentation, but treat
> the first deployment as a test, and use the checklist at the end.

## Target

```mermaid
flowchart LR
    U[User / client app] -->|Entra ID token| CA[Container App: aegis-api]
    CA -->|managed identity| AOAI[Azure OpenAI<br/>chat + embedding deployments]
    CA -->|managed identity| SRCH[Azure AI Search<br/>index aegis-chunks]
    CA -->|managed identity| KV[Key Vault]
    CA --> FS[(Azure Files: SQLite)]
    CA --> LA[Log Analytics]
```

## 1. Prerequisites

- Azure CLI ≥ 2.60 with Bicep (`az bicep install`), signed in with rights to create resources and role assignments.
- An Azure OpenAI resource in the target resource group with two deployments: a chat model
  and an embedding model. Note the deployment names and the embedding dimensions
  (1536 for `text-embedding-3-small`, 3072 for `-large` unless reduced).
- A container registry with the image pushed:
  ```bash
  az acr build -r <registry> -t aegis:0.1.0 .
  ```

## 2. Entra ID app registration (API)

1. *App registrations → New registration* → "Aegis API", single tenant.
2. *Expose an API* → set the Application ID URI (`api://<client-id>`). This is `entraAudience`.
3. *App roles* → create three roles, allowed member types "Users/Groups" and "Applications":
   `Aegis.Viewer`, `Aegis.Contributor`, `Aegis.Admin`.
4. *Enterprise applications → Aegis API → Users and groups* → assign people or groups to roles.
5. Optional, to use groups for restricted documents: *Token configuration → Add groups claim*
   (security groups, emitted as object ids). Use those ids in `allowed_groups`.
6. For the Streamlit console or another client, register a client app with a delegated
   permission on the API, or paste a token obtained with
   `az account get-access-token --resource api://<client-id>`.

Aegis maps the tenant to the token's `tid` claim by default (one Aegis tenant per Entra
directory). To serve several customer tenants from one directory, put a custom claim in the
token (e.g. via a claims mapping policy) and set `AEGIS_AUTH__ENTRA_TENANT_CLAIM`.

## 3. Deploy the template

```bash
az group create -n rg-aegis -l westeurope
cp infra/azure/main.parameters.example.json infra/azure/main.parameters.json   # fill it in
az deployment group create -g rg-aegis -f infra/azure/main.bicep -p @infra/azure/main.parameters.json
```

The template creates Log Analytics, a Container Apps environment, a user-assigned managed
identity, Key Vault (RBAC), a storage account with a file share, Azure AI Search (Basic,
optional), and the API container app. It assigns the identity these roles:

| Scope | Role |
|---|---|
| Key Vault | Key Vault Secrets User |
| Azure OpenAI | Cognitive Services OpenAI User |
| Azure AI Search | Search Index Data Contributor, Search Service Contributor |

Grant **AcrPull** on your registry to the identity yourself (the registry may live elsewhere).
Azure AI Search must allow Entra authentication (the template sets `aadOrApiKey`).

## 4. Configuration in Azure

The container app gets these settings from the template (no secrets):

```
AEGIS_ENVIRONMENT=production         AEGIS_AUTH__MODE=entra
AEGIS_LLM__PROVIDER=azure_openai     AEGIS_EMBEDDINGS__PROVIDER=azure_openai
AEGIS_AZURE_OPENAI__USE_ENTRA_ID=true
AEGIS_VECTOR_STORE=azure_search      AEGIS_AZURE_SEARCH__USE_ENTRA_ID=true
AEGIS_SECRET_PROVIDER=keyvault       AZURE_CLIENT_ID=<managed identity client id>
```

Production mode refuses local auth and the dev-token endpoint, and hides `/docs`.
If you must use keys instead of managed identity, store them in Key Vault as
`aegis-azure-openai--api-key` and `aegis-azure-search--api-key` (setting names, lower-case,
`_` → `-`) and leave `USE_ENTRA_ID=false`.

## 5. Storage

SQLite on an Azure Files share supports a single writer, so the template pins one replica.
Before scaling out, create an Azure Database for PostgreSQL flexible server, install a
driver (`pip install "psycopg[binary]"`), and set
`AEGIS_DATABASE_URL=postgresql+psycopg://…` (store it in Key Vault). Vectors are already in
Azure AI Search, which scales on its own.

## 6. Post-deployment checklist

| Check | How | Expected |
|---|---|---|
| Container starts | `az containerapp logs show -g rg-aegis -n aegis-api --follow` | `aegis_started` with `vector_store=azure_search` |
| Liveness / readiness | `curl https://<fqdn>/health`, `/ready` | 200, `"status": "ready"` |
| Index created | Azure portal → Search → Indexes | `aegis-chunks` with `content_vector` |
| Entra auth | `TOKEN=$(az account get-access-token --resource api://<id> --query accessToken -o tsv)`; `curl -H "Authorization: Bearer $TOKEN" https://<fqdn>/api/v1/auth/me` | your oid, tid and roles |
| No token | `curl https://<fqdn>/api/v1/documents` | 401 |
| Upload + query | `scripts/api_examples.sh` with `AEGIS_API` and a real token | 201, answer with citations |
| OpenAI via identity | query works with no API key configured | no 401 from Azure OpenAI in logs |
| Key Vault | remove a key from settings, store it in the vault | still works |
| Dev token disabled | `POST /api/v1/auth/dev-token` | 404 |

Record the results in `AZURE_VALIDATION_REPORT.md`.

## Costs to keep in mind

Azure AI Search Basic is billed per hour whether used or not; Container Apps with one
always-on replica, Log Analytics ingestion and Azure OpenAI tokens add up. Delete the
resource group when finished: `az group delete -n rg-aegis`.
