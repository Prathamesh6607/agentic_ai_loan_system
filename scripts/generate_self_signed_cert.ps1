param(
    [string]$certPath = "cert.pem",
    [string]$keyPath = "key.pem",
    [string]$commonName = "localhost"
)

# Windows PowerShell script to generate a self-signed certificate and export PEM files using OpenSSL (if available).
if (!(Get-Command openssl -ErrorAction SilentlyContinue)) {
    Write-Host "OpenSSL not found in PATH. Install OpenSSL or use mkcert."
    exit 1
}

$certFile = "temp_cert.pem"
openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout $keyPath -out $certFile -subj "/CN=$commonName"
openssl rsa -in $keyPath -out $keyPath
mv $certFile $certPath
Write-Host "Generated $certPath and $keyPath"
