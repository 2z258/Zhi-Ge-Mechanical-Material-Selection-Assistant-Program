$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $env:LocalAppData 'Python\bin\python.exe'
if (!(Test-Path -LiteralPath $python)) { $python = 'python' }
Set-Location -LiteralPath $root
& $python (Join-Path $root 'run.py')
if ($LASTEXITCODE -ne 0) { Read-Host '启动失败，按回车键关闭' }
