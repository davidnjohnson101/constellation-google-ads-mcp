$ErrorActionPreference = 'Stop'
$global:NegativeDeployFixture = @{ Calls = [System.Collections.Generic.List[object]]::new(); ServiceReads = 0 }
$global:NegativeDeployFixture.BaseSpec = @{
    serviceAccountName = 'runtime@example.test'
    containers = @(@{ env = @(
        @{ name = 'GOOGLE_ADS_MCP_OAUTH_CLIENT_ID'; value = 'test-client' },
        @{ name = 'GOOGLE_ADS_LOGIN_CUSTOMER_ID'; value = '4599605095' },
        @{ name = 'RECOMMENDATION_CENTER_URL'; value = 'https://retired.example.test' },
        @{ name = 'RECOMMENDATION_CENTER_INGESTION_KEY'; valueFrom = @{ secretKeyRef = @{ name = 'retired-key'; key = 'latest' } } },
        @{ name = 'RECOMMENDATION_CENTER_SIWC_BYPASS_TOKEN'; valueFrom = @{ secretKeyRef = @{ name = 'retired-bypass'; key = 'latest' } } }
    ) })
}
$global:NegativeDeployFixture.StagedSpec = $null

function global:git {
    if ($args[0] -eq 'rev-parse') { '0123456789ab' }
    $global:LASTEXITCODE = 0
}

function global:Test-NegativesCloud {
    $global:NegativeDeployFixture.Calls.Add(@($args))
    $global:LASTEXITCODE = 0
    $prefix = ($args | Select-Object -First 3) -join ' '
    switch ($prefix) {
        'run services describe' {
            $global:NegativeDeployFixture.ServiceReads++
            @{
                spec = @{ template = @{ spec = $global:NegativeDeployFixture.BaseSpec } }
                status = @{ traffic = @(
                    @{ revisionName = 'google-ads-mcp-current'; percent = 100 },
                    @{ revisionName = 'google-ads-mcp-staged'; percent = 0; tag = 'negatives-review'; url = 'https://review.example.test' }
                ) }
            } | ConvertTo-Json -Depth 20 -Compress
        }
        'run revisions describe' {
            $fixtureSpec = if ($args[3] -eq 'google-ads-mcp-current') { $global:NegativeDeployFixture.BaseSpec } else { $global:NegativeDeployFixture.StagedSpec }
            @{ status = @{ imageDigest = 'us-central1-docker.pkg.dev/test/repo/image@sha256:1111111111111111111111111111111111111111111111111111111111111111' }; spec = $fixtureSpec } | ConvertTo-Json -Depth 20 -Compress
        }
        'secrets list --filter=name:google-ads-negative-keyword-preview-key' { 'existing-secret' }
        'secrets versions list' { '1' }
        default {
            if ($args.Count -lt 3) { throw 'Cloud command arguments were lost.' }
            if ($args[0] -eq 'run' -and $args[1] -eq 'deploy') {
                $fixtureSpec = $global:NegativeDeployFixture.BaseSpec | ConvertTo-Json -Depth 20 | ConvertFrom-Json -AsHashtable
                $fixtureEnv = @{}
                foreach ($item in $fixtureSpec.containers[0].env) { $fixtureEnv[$item.name] = $item }
                foreach ($arg in $args) {
                    if ($arg -like '--remove-env-vars=*' -or $arg -like '--remove-secrets=*') {
                        foreach ($key in ($arg -split '=', 2)[1].Split(',')) { $fixtureEnv.Remove($key) }
                    }
                }
                $updateIndex = [array]::IndexOf($args, '--update-env-vars')
                $updates = if ($updateIndex -ge 0) { $args[$updateIndex + 1].Split(',') } else { @() }
                foreach ($pair in $updates) {
                    $key, $value = $pair -split '=', 2
                    $fixtureEnv[$key] = @{ name = $key; value = $value }
                }
                $secretUpdateIndex = [array]::IndexOf($args, '--update-secrets')
                $secretUpdates = if ($secretUpdateIndex -ge 0) { $args[$secretUpdateIndex + 1].Split(',') } else { @() }
                foreach ($pair in $secretUpdates) {
                    $key, $value = $pair -split '=', 2
                    $secretName, $version = $value -split ':', 2
                    $fixtureEnv[$key] = @{ name = $key; valueFrom = @{ secretKeyRef = @{ name = $secretName; key = $version } } }
                }
                $fixtureSpec.containers[0].env = @($fixtureEnv.Values)
                $global:NegativeDeployFixture.StagedSpec = $fixtureSpec
            }
        }
    }
}

try {
    & (Join-Path (Split-Path -Parent $PSScriptRoot) 'deploy_negative_keywords.ps1') -CloudCli Test-NegativesCloud | Out-Null
    $deploys = @($global:NegativeDeployFixture.Calls | Where-Object { $_[0] -eq 'run' -and $_[1] -eq 'deploy' })
    if ($deploys.Count -ne 1 -or $deploys[0] -notcontains '--no-traffic') { throw 'Expected exactly one staged deployment with no production traffic.' }
    if ($deploys[0] -contains '--set-env-vars' -or $deploys[0] -contains '--set-secrets') { throw 'Existing settings must be preserved.' }
    $retiredNames = @('RECOMMENDATION_CENTER_URL', 'RECOMMENDATION_CENTER_INGESTION_KEY', 'RECOMMENDATION_CENTER_SIWC_BYPASS_TOKEN')
    $stagedNames = @($global:NegativeDeployFixture.StagedSpec.containers[0].env.name)
    if ($stagedNames | Where-Object { $_ -in $retiredNames }) { throw 'The retired portal configuration must be removed from the staged revision.' }
    if ('GOOGLE_ADS_MCP_OAUTH_CLIENT_ID' -notin $stagedNames -or 'GOOGLE_ADS_LOGIN_CUSTOMER_ID' -notin $stagedNames) { throw 'Interactive OAuth and manager account settings must survive cleanup.' }
    $builds = @($global:NegativeDeployFixture.Calls | Where-Object { $_[0] -eq 'builds' -and $_[1] -eq 'submit' })
    if ($builds.Count -ne 1 -or -not (($builds[0] -join ' ') -match '_BASE_IMAGE=.+@sha256:1{64}')) { throw 'The build must extend the exact serving image.' }
    if ($global:NegativeDeployFixture.ServiceReads -ne 2) { throw 'Expected post-deployment readback.' }
    'Deployment behavior test passed.'

    $global:NegativeDeployFixture.BaseSpec.containers[0].env += @(
        @{ name = 'GOOGLE_ADS_MCP_NEGATIVES_ALLOWED_CUSTOMER_IDS'; value = '4357201747' },
        @{ name = 'GOOGLE_ADS_MCP_NEGATIVES_ALLOW_MCC_DESCENDANTS'; value = 'false' },
        @{ name = 'GOOGLE_ADS_MCP_ENABLE_NEGATIVE_KEYWORD_WRITES'; value = 'false' },
        @{ name = 'GOOGLE_ADS_MCP_NEGATIVES_SIGNING_KEY'; valueFrom = @{ secretKeyRef = @{ name = 'existing-preview-key'; key = '4' } } }
    )
    $global:NegativeDeployFixture.Calls.Clear()
    $global:NegativeDeployFixture.StagedSpec = $null
    & (Join-Path (Split-Path -Parent $PSScriptRoot) 'deploy_negative_keywords.ps1') -CloudCli Test-NegativesCloud -RetireRecommendationCenter | Out-Null
    $preserved = @('GOOGLE_ADS_MCP_NEGATIVES_ALLOWED_CUSTOMER_IDS', 'GOOGLE_ADS_MCP_NEGATIVES_ALLOW_MCC_DESCENDANTS', 'GOOGLE_ADS_MCP_ENABLE_NEGATIVE_KEYWORD_WRITES', 'GOOGLE_ADS_MCP_NEGATIVES_SIGNING_KEY')
    foreach ($name in $preserved) {
        $before = $global:NegativeDeployFixture.BaseSpec.containers[0].env | Where-Object { $_.name -eq $name } | ConvertTo-Json -Depth 10 -Compress
        $after = $global:NegativeDeployFixture.StagedSpec.containers[0].env | Where-Object { $_.name -eq $name } | ConvertTo-Json -Depth 10 -Compress
        if ($before -cne $after) { throw "Retirement changed existing write scope or signing configuration: $name" }
    }
    if ($global:NegativeDeployFixture.Calls | Where-Object { $_[0] -eq 'secrets' }) { throw 'Retirement must not create secrets or change secret IAM.' }
    if ($global:NegativeDeployFixture.StagedSpec.containers[0].env | Where-Object { $_.name -in $retiredNames }) { throw 'Retirement left portal references configured.' }
    'Retirement scope-preservation test passed.'
}
finally {
    Remove-Item Function:\git -ErrorAction SilentlyContinue
    Remove-Item Function:\Test-NegativesCloud -ErrorAction SilentlyContinue
    Remove-Variable NegativeDeployFixture -Scope Global -ErrorAction SilentlyContinue
}
