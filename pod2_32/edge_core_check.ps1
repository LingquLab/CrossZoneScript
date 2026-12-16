param([string]$WebSocketUri, [string]$TraceRoot, [int]$ExpectedCases=16, [int]$LastRank=31,
      [string]$CasePattern='^bs(32|64|128|256|512|1024)_(mte|urma)_(org|sentinel)$')
$ErrorActionPreference = 'Stop'
$socket = [System.Net.WebSockets.ClientWebSocket]::new()
$token = [System.Threading.CancellationToken]::None
$script:sequence = 0
$socket.ConnectAsync([Uri]$WebSocketUri, $token).GetAwaiter().GetResult()

function Invoke-Cdp([string]$Method, [hashtable]$Parameters) {
    $script:sequence += 1
    $callId = $script:sequence
    $message = @{id=$callId; method=$Method; params=$Parameters} | ConvertTo-Json -Depth 12 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($message)
    $socket.SendAsync([ArraySegment[byte]]::new($bytes), [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $token).GetAwaiter().GetResult()
    while ($true) {
        $stream = [System.IO.MemoryStream]::new()
        try {
            do {
                $buffer = [byte[]]::new(1048576)
                $received = $socket.ReceiveAsync([ArraySegment[byte]]::new($buffer), $token).GetAwaiter().GetResult()
                if ($received.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { throw 'CDP connection closed' }
                $stream.Write($buffer, 0, $received.Count)
            } while (-not $received.EndOfMessage)
            $reply = [System.Text.Encoding]::UTF8.GetString($stream.ToArray()) | ConvertFrom-Json
        } finally { $stream.Dispose() }
        if ($reply.id -ne $callId) { continue }
        if ($reply.error) { throw ($reply.error | ConvertTo-Json -Compress) }
        if ($reply.result.exceptionDetails) { throw ($reply.result.exceptionDetails | ConvertTo-Json -Depth 6 -Compress) }
        return $reply.result
    }
}

try {
    $navigation = Invoke-Cdp 'Page.navigate' @{url='edge://tracing/'}
    if ($navigation.errorText) { throw ('Edge tracing navigation failed: '+$navigation.errorText) }
    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $probe = Invoke-Cdp 'Runtime.evaluate' @{expression="typeof tr !== 'undefined' && !!tr.Model && !!tr.importer && !!tr.importer.Import"; returnByValue=$true}
        if ($probe.result.value -eq $true) { $ready=$true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) { throw 'Edge tracing importer did not become available' }
    $template = @'
(() => {
  const trace = __TRACE__;
  const model = new tr.Model();
  new tr.importer.Import(model).importTraces([trace]);
  return model.getAllProcesses().sort((a,b) => a.compareTo(b)).map(p => ({
    name:p.name, sort:p.sortIndex,
    threads:Object.values(p.threads).sort((a,b) => a.compareTo(b)).map(t => ({name:t.name, sort:t.sortIndex, slices:t.sliceGroup.length}))
  }));
})()
'@
    $verified = @()
    foreach ($folder in (Get-ChildItem -LiteralPath $TraceRoot -Directory | Where-Object {$_.Name -match $CasePattern} | Sort-Object Name)) {
        foreach ($rank in @(0,$LastRank)) {
            $path = Join-Path $folder.FullName ('rank{0:D2}.json' -f $rank)
            $text = [System.IO.File]::ReadAllText($path)
            $expression = $template.Replace('__TRACE__', $text)
            $result = Invoke-Cdp 'Runtime.evaluate' @{expression=$expression; returnByValue=$true; timeout=60000}
            $groups = @($result.result.value)
            if ($groups.Count -ne 2) { throw ('Expected AIC and AIV process groups: '+$path) }
            for ($group = 0; $group -lt 2; $group++) {
                $label = if ($group -eq 0) {'AIC'} else {'AIV'}
                $count = if ($group -eq 0) {32} else {64}
                if ($groups[$group].name -ne ('Rank {0:D2} {1}' -f $rank,$label) -or $groups[$group].sort -ne $group) { throw ('Incorrect process ordering: '+$path) }
                $threads = @($groups[$group].threads)
                if ($threads.Count -ne $count) { throw ('Missing core tracks: '+$path) }
                for ($core = 0; $core -lt $count; $core++) {
                    if ($threads[$core].name -ne ('{0} {1:D2}' -f $label,$core) -or $threads[$core].sort -ne $core -or $threads[$core].slices -lt 1) { throw ('Incorrect numeric core ordering: '+$path) }
                }
            }
            $verified += @{case=$folder.Name; rank=$rank; aic=32; aiv=64; numeric_order=$true}
        }
    }
    if ($verified.Count -ne 2*$ExpectedCases) { throw 'Unexpected Edge import sample count' }
    @{stage='EDGE_IMPORT_VERIFIED'; samples=$verified.Count; case_folders=$ExpectedCases; aic=32; aiv=64; numeric_order=$true} | ConvertTo-Json -Compress
} finally {
    try { Invoke-Cdp 'Browser.close' @{} | Out-Null } catch {}
    $socket.Dispose()
}
