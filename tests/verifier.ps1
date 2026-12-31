# Essai depuis le poste Windows, une fois les quatre services en marche.
$ErrorActionPreference = "Stop"

function Assert-CodeHttp([string]$Url, [int]$Attendu, [string]$Methode = "GET") {
    # La CA locale n'a pas de service de révocation. Vérifier sa signature et le nom.
    $code = curl.exe --silent --show-error --noproxy '*' --ssl-revoke-best-effort --max-time 10 --cacert $certificat --output NUL --write-out '%{http_code}' --request $Methode $Url
    if ($LASTEXITCODE -ne 0 -or $code -ne "$Attendu") {
        throw "$Methode $Url - HTTP $code (attendu $Attendu)"
    }
    Write-Output "$Methode $Url - HTTP $code"
}

$ids = docker compose ps -q
if ($LASTEXITCODE -ne 0 -or @($ids).Count -ne 4) {
    throw "Les quatre services doivent fonctionner."
}
$conteneurs = docker inspect $ids | ConvertFrom-Json
foreach ($nom in "api", "ollama", "qdrant") {
    $service = $conteneurs | Where-Object { $_.Config.Labels.'com.docker.compose.service' -eq $nom }
    if (!$service -or $service.HostConfig.PortBindings.PSObject.Properties.Name) {
        throw "$nom absent ou port publie."
    }
    foreach ($reseau in $service.NetworkSettings.Networks.PSObject.Properties.Name) {
        $interne = docker network inspect $reseau --format '{{.Internal}}'
        if ($interne -ne "true") { throw "Reseau non interne pour $nom." }
    }
    Write-Output "$nom - reseau interne, aucun port publie"
}

$certificat = [System.IO.Path]::GetTempFileName()
try {
    docker compose cp nginx:/etc/nginx/local/ca.pem $certificat
    if ($LASTEXITCODE -ne 0) { throw "Certificat local indisponible." }
    Assert-CodeHttp "http://127.0.0.1:8080/health" 308
    Assert-CodeHttp "https://127.0.0.1:8443/health" 200
    Assert-CodeHttp "https://127.0.0.1:8443/" 200
    Assert-CodeHttp "https://127.0.0.1:8443/app.js" 200
    Assert-CodeHttp "https://127.0.0.1:8443/style.css" 200
    Assert-CodeHttp "https://127.0.0.1:8443/api/session" 200 "POST"
    Assert-CodeHttp "https://127.0.0.1:8443/classer" 401 "POST"
    Assert-CodeHttp "https://127.0.0.1:8443/api/tags" 404
    Assert-CodeHttp "https://127.0.0.1:8443/collections" 404
} finally {
    Remove-Item -LiteralPath $certificat
}

# Une rafale de corps vides teste la limite sans envoyer de texte au modele.
$sonde = @'
for i in 1 2 3 4 5 6 7 8 9 10; do
    curl --silent --show-error --cacert /etc/nginx/local/ca.pem \
        -H "X-API-Key: $(cat /etc/nginx/local/api-key)" \
        --json '{}' -o /dev/null --write-out '%{http_code}\n' https://127.0.0.1/classer
done
# Fin du test.
'@
$codes = $sonde.Replace("`r", "") | docker compose exec -T nginx sh
if ($LASTEXITCODE -ne 0 -or $codes -notcontains "422" -or $codes -notcontains "429") {
    throw "Rejet ou limite de debit inattendu - $codes"
}
Write-Output "Messages invalides et limite de debit - HTTP $codes"
