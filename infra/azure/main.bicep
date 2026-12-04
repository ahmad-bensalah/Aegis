// Aegis on Azure Container Apps.
//
// Creates: Log Analytics, a Container Apps environment, a user-assigned managed identity,
// Key Vault (RBAC mode), an Azure Files share for the SQLite database, optionally an Azure AI
// Search service, and the API container app. Azure OpenAI is referenced as an existing
// resource (model availability and quota differ per region and subscription, so deployments
// are created by hand or by a separate template).
//
// Not deployed or tested in this project (no Azure subscription was available).
// See docs/AZURE_DEPLOYMENT.md for the full procedure and the post-deployment checks.

targetScope = 'resourceGroup'

@description('Short prefix for resource names, 3-10 lowercase letters/digits.')
@minLength(3)
@maxLength(10)
param prefix string

param location string = resourceGroup().location

@description('Container image, e.g. <registry>.azurecr.io/aegis:0.1.0')
param image string

@description('Registry login server (leave empty for a public image). Grant the identity AcrPull on that registry.')
param registryServer string = ''

@description('Entra tenant id that issues tokens for the API.')
param entraTenantId string = subscription().tenantId

@description('Audience of the API app registration, e.g. api://<client-id>.')
param entraAudience string

@description('Name of an existing Azure OpenAI account in this resource group.')
param openAiAccountName string

param chatDeployment string
param embeddingDeployment string
param embeddingDimensions int = 1536

@description('Create an Azure AI Search service (basic tier). If false, set existingSearchEndpoint.')
param createSearch bool = true
param existingSearchEndpoint string = ''

var suffix = uniqueString(resourceGroup().id, prefix)
var searchName = '${prefix}-search-${suffix}'
var searchEndpoint = createSearch ? 'https://${searchName}.search.windows.net' : existingSearchEndpoint

// Built-in role definition ids
var roleKeyVaultSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'
var roleOpenAiUser = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
var roleSearchIndexDataContributor = '8ebe5a00-799e-43f5-93ac-243d3dce84a7'
var roleSearchServiceContributor = '7ca78c08-252a-4471-8644-bb5ff32d4ba0'

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs-${suffix}'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-id-${suffix}'
  location: location
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: take('${prefix}kv${suffix}', 24)
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    enablePurgeProtection: true
    publicNetworkAccess: 'Enabled'
  }
}

resource vaultSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, identity.id, roleKeyVaultSecretsUser)
  scope: vault
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleKeyVaultSecretsUser)
  }
}

resource openAi 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: openAiAccountName
}

resource openAiUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(openAi.id, identity.id, roleOpenAiUser)
  scope: openAi
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleOpenAiUser)
  }
}

resource search 'Microsoft.Search/searchServices@2023-11-01' = if (createSearch) {
  name: searchName
  location: location
  sku: { name: 'basic' }
  properties: {
    replicaCount: 1
    partitionCount: 1
    semanticSearch: 'free'
    authOptions: { aadOrApiKey: { aadAuthFailureMode: 'http401WithBearerChallenge' } }
  }
}

resource searchData 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createSearch) {
  name: guid(searchName, identity.id, roleSearchIndexDataContributor)
  scope: search
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleSearchIndexDataContributor)
  }
}

// Needed once, so the app can create its index at start-up.
resource searchService 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (createSearch) {
  name: guid(searchName, identity.id, roleSearchServiceContributor)
  scope: search
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleSearchServiceContributor)
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${prefix}st${suffix}', 24)
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false, supportsHttpsTrafficOnly: true }
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  name: '${storage.name}/default/aegis-data'
  properties: { shareQuota: 10 }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env-${suffix}'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: { customerId: logs.properties.customerId, sharedKey: logs.listKeys().primarySharedKey }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: 'aegisdata'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: 'aegis-data'
      accessMode: 'ReadWrite'
    }
  }
}

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-api'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  dependsOn: [ vaultSecretsUser, openAiUser, envStorage ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      ingress: { external: true, targetPort: 8000, transport: 'auto', allowInsecure: false }
      registries: empty(registryServer) ? [] : [ { server: registryServer, identity: identity.id } ]
      activeRevisionsMode: 'Single'
    }
    template: {
      containers: [
        {
          name: 'api'
          image: image
          resources: { cpu: json('1.0'), memory: '2Gi' }
          env: [
            { name: 'AEGIS_ENVIRONMENT', value: 'production' }
            { name: 'AEGIS_DATA_DIR', value: '/var/lib/aegis' }
            { name: 'AEGIS_AUTH__MODE', value: 'entra' }
            { name: 'AEGIS_AUTH__ENTRA_TENANT_ID', value: entraTenantId }
            { name: 'AEGIS_AUTH__ENTRA_AUDIENCE', value: entraAudience }
            { name: 'AEGIS_LLM__PROVIDER', value: 'azure_openai' }
            { name: 'AEGIS_EMBEDDINGS__PROVIDER', value: 'azure_openai' }
            { name: 'AEGIS_EMBEDDINGS__DIMENSIONS', value: string(embeddingDimensions) }
            { name: 'AEGIS_AZURE_OPENAI__ENDPOINT', value: openAi.properties.endpoint }
            { name: 'AEGIS_AZURE_OPENAI__USE_ENTRA_ID', value: 'true' }
            { name: 'AEGIS_AZURE_OPENAI__CHAT_DEPLOYMENT', value: chatDeployment }
            { name: 'AEGIS_AZURE_OPENAI__EMBEDDING_DEPLOYMENT', value: embeddingDeployment }
            { name: 'AEGIS_VECTOR_STORE', value: 'azure_search' }
            { name: 'AEGIS_AZURE_SEARCH__ENDPOINT', value: searchEndpoint }
            { name: 'AEGIS_AZURE_SEARCH__USE_ENTRA_ID', value: 'true' }
            { name: 'AEGIS_SECRET_PROVIDER', value: 'keyvault' }
            { name: 'AEGIS_KEY_VAULT_URL', value: vault.properties.vaultUri }
            // DefaultAzureCredential picks the user-assigned identity with this:
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
          ]
          volumeMounts: [ { volumeName: 'data', mountPath: '/var/lib/aegis' } ]
          probes: [
            { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 30 }
            { type: 'Readiness', httpGet: { path: '/ready', port: 8000 }, periodSeconds: 15, initialDelaySeconds: 10 }
          ]
        }
      ]
      volumes: [ { name: 'data', storageType: 'AzureFile', storageName: envStorage.name } ]
      // SQLite on a file share supports one writer: keep a single replica, or move the
      // database to Azure Database for PostgreSQL (AEGIS_DATABASE_URL) before scaling out.
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

output apiUrl string = 'https://${api.properties.configuration.ingress.fqdn}'
output keyVaultUri string = vault.properties.vaultUri
output managedIdentityClientId string = identity.properties.clientId
output searchEndpoint string = searchEndpoint
