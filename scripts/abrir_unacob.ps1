# Abre o UNACOB neste computador: backend + tela + navegador, em uma janela so.
# Fechar a janela (ou apertar Enter nela) encerra tudo. Texto sem acento: o
# PowerShell 5.1 le este arquivo como ANSI.
$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'UNACOB (computador)'
$raiz = Split-Path $PSScriptRoot -Parent
$backend = Join-Path $raiz 'webapp\backend'
$frontend = Join-Path $raiz 'webapp\frontend'
$python = Join-Path $backend 'venv\Scripts\python.exe'
$vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
$site = 'http://localhost:5173'
$processos = @()

function Test-Endereco($url, $texto) {
    try { return (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 2).Content -match $texto } catch { return $false }
}
function Test-Backend { Test-Endereco 'http://127.0.0.1:8000/api/health' 'unacob-backend' }
function Test-Tela { Test-Endereco "$site/api/health" 'unacob-backend' }

function Start-Parte($nome, $programa, $argumentos, $pasta, $pronto) {
    if (& $pronto) { Write-Host "  $nome ja estava aberto."; return }
    Write-Host "  Abrindo $nome..."
    $log = Join-Path $env:TEMP "unacob_$nome"
    $p = Start-Process $programa $argumentos -WorkingDirectory $pasta -NoNewWindow -PassThru `
        -RedirectStandardOutput "$log.log" -RedirectStandardError "$log.erro.log"
    $script:processos += $p
    $limite = (Get-Date).AddSeconds(90)
    while (-not (& $pronto)) {
        if ($p.HasExited -or (Get-Date) -gt $limite) {
            Get-Content "$log.log", "$log.erro.log" -Tail 15 | Write-Host
            throw "$nome nao abriu. Mande uma foto desta tela para o suporte."
        }
        Start-Sleep -Milliseconds 500
    }
}

try {
    Write-Host "`n  UNACOB - abrindo, aguarde...`n" -ForegroundColor Cyan
    if (-not (Test-Path $python)) { throw "Nao encontrei $python" }
    if (-not (Test-Path $vite)) { throw "Nao encontrei $vite (rode 'npm install' em $frontend)" }

    Start-Parte 'backend' $python '-m uvicorn main:app --host 127.0.0.1 --port 8000' $backend ${function:Test-Backend}
    Start-Parte 'tela' 'node.exe' "`"$vite`" --host localhost --port 5173 --strictPort" $frontend ${function:Test-Tela}

    if (-not $env:UNACOB_SEM_NAVEGADOR) { Start-Process $site }
    Write-Host "`n  PRONTO: $site" -ForegroundColor Green
    Write-Host '  Este e o banco do COMPUTADOR, nao o do site unacobadmin.com.br.' -ForegroundColor Yellow
    Write-Host "  Deixe esta janela aberta enquanto usa (pode minimizar).`n"
    if ($processos) { Read-Host '  Para encerrar, aperte Enter' | Out-Null }
    else { Start-Sleep -Seconds 4 }
}
catch {
    Write-Host "`n  ERRO: $($_.Exception.Message)" -ForegroundColor Red
    Read-Host '  Aperte Enter para fechar' | Out-Null
}
finally {
    foreach ($p in $processos) { if (-not $p.HasExited) { & taskkill.exe /PID $p.Id /T /F 2>&1 | Out-Null } }
}
