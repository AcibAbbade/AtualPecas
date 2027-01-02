param(
  [string]$TestPayload = "",
  [string]$PrintBytes = "",
  [string]$PrinterKind = "",
  [string]$PrinterName = "",
  [string]$PrinterPort = "",
  [string]$ResultFile = "",
  [switch]$ScanNetwork,
  [string]$ScanResultFile = ""
)

if ($ResultFile) { try { [IO.File]::WriteAllText($ResultFile, 'INICIADO') } catch { } }
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$script:AgentVersion = '20270101.1'
$script:ScriptPath = $PSCommandPath
if (-not $script:ScriptPath) { $script:ScriptPath = $MyInvocation.MyCommand.Path }
if (-not $script:ScriptPath) { $script:ScriptPath = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Definition) 'agente.ps1' }
$script:ScriptDir = Split-Path -Parent $script:ScriptPath
$script:PtBr = [Globalization.CultureInfo]::GetCultureInfo('pt-BR')
$script:Invariant = [Globalization.CultureInfo]::InvariantCulture
$script:Cp860 = [Text.Encoding]::GetEncoding(860)

function FmtMoney([double]$value) {
  return 'R$ ' + $value.ToString('N2', $script:PtBr)
}

function CenterStr([string]$text, [int]$width) {
  $s = [string]$text
  $pad = $width - $s.Length
  if ($pad -le 0) { return $s }
  $left = [int][math]::Floor($pad / 2)
  return (' ' * $left) + $s
}

function RightStr([string]$left, [string]$right, [int]$width) {
  $space = $width - $left.Length - $right.Length
  if ($space -lt 1) { return $left + ' ' + $right }
  return $left + (' ' * $space) + $right
}

function WrapStr([string]$text, [int]$width) {
  $out = @()
  $s = [string]$text
  while ($s.Length -gt $width) {
    $out += $s.Substring(0, $width)
    $s = $s.Substring($width)
  }
  $out += $s
  return $out
}

function GetBodyLines($payload) {
  $W = 40
  $order = $payload.order
  $items = @($payload.items)
  $training = ($payload.training -eq $true)
  $origin = 'Nao informada'
  if ($payload.origin -eq 'whatsapp') { $origin = 'Online' }
  elseif ($payload.origin -eq 'presencial') { $origin = 'Balcao' }

  $dataStr = ''
  $requested = ''
  if ($null -ne $order -and $null -ne $order.requested_at) { $requested = [string]$order.requested_at }
  if ($requested) {
    try {
      $dto = [DateTimeOffset]::Parse($requested, $script:Invariant, [Globalization.DateTimeStyles]::RoundtripKind)
      $local = $dto.ToOffset([TimeSpan]::FromHours(-3))
      $dataStr = $local.ToString('dd/MM/yyyy HH:mm', $script:Invariant)
    } catch {
      $dataStr = $requested
    }
  }

  $paymentRaw = ''
  if ($null -ne $order -and $null -ne $order.payment_method) { $paymentRaw = [string]$order.payment_method }
  $payment = 'A confirmar'
  if ($paymentRaw -eq 'pix') { $payment = 'Pix' }
  elseif ($paymentRaw -eq 'dinheiro') { $payment = 'Dinheiro' }
  elseif ($paymentRaw -eq 'credito') { $payment = 'Credito' }
  elseif ($paymentRaw -eq 'nao_informado') { $payment = 'Pago - meio nao informado' }
  elseif ($paymentRaw) { $payment = $paymentRaw }

  $total = 0.0
  foreach ($it in $items) {
    $total += ([double]$it.quantity) * ([double]$it.price)
  }

  $lines = New-Object System.Collections.Generic.List[string]
  $lines.Add('<<TITLE>>')
  $lines.Add('<<CENTER>>Rua Quinze de Novembro, 377 - Centro')
  $lines.Add('<<CENTER>>Sao Jose dos Campos/SP CEP 12210-070')
  $lines.Add(('-' * $W))
  if ($training) {
    $lines.Add('<<CENTER>>*** TESTE - SEM VALOR COMERCIAL ***')
    $lines.Add(('-' * $W))
  }
  $number = 'TESTE'
  if ($null -ne $order -and $null -ne $order.order_number) { $number = [string]$order.order_number }
  $lines.Add('<<CENTER>>PEDIDO ' + $number)
  if ($dataStr) { $lines.Add(('Data: ' + $dataStr)) }
  $customer = 'Nao informado'
  if ($null -ne $order -and $order.customer_name) { $customer = [string]$order.customer_name }
  $lines.Add(('Cliente: ' + $customer))
  $lines.Add(('-' * $W))
  $lines.Add('ITENS')

  foreach ($it in $items) {
    $qty = [double]$it.quantity
    $qtyStr = ''
    if ($qty -eq [math]::Floor($qty)) { $qtyStr = [string][int64]$qty }
    else { $qtyStr = $qty.ToString('0.######', $script:Invariant) }
    $name = 'Item'
    if ($null -ne $it.name) { $name = [string]$it.name }
    $val = FmtMoney ($qty * [double]$it.price)
    $one = $qtyStr + 'x ' + $name
    $avail = [math]::Max(8, $W - $val.Length - 1)
    if ($one.Length -le $avail) {
      $lines.Add((RightStr $one $val $W))
    } else {
      $chunks = @(WrapStr $one $avail)
      for ($i = 0; $i -lt ($chunks.Count - 1); $i++) {
        $lines.Add([string]$chunks[$i])
      }
      $lines.Add((RightStr ([string]$chunks[$chunks.Count - 1]) $val $W))
    }
  }

  $lines.Add(('-' * $W))
  $lines.Add((RightStr 'TOTAL' (FmtMoney $total) $W))
  $lines.Add(('-' * $W))
  $seller = 'Nao informada'
  if ($null -ne $order -and $order.seller_name) { $seller = [string]$order.seller_name }
  $lines.Add(('Vendedora: ' + $seller))
  $lines.Add(('Pagamento: ' + $payment))
  $lines.Add(('Tipo pedido: ' + $origin))
  return ,$lines
}

function GetViaText($payload, [string]$label) {
  $W = 42
  $lines = GetBodyLines $payload
  $lines.Insert(3, ('<<CENTER>>VIA ' + $label))
  $out = @()
  foreach ($line in $lines) {
    if (-not $line) { $out += '' }
    elseif ($line -eq '<<TITLE>>') { $out += $line }
    elseif ($line.StartsWith('<<CENTER>>')) {
      $text = $line.Substring(10)
      $pad = $W - $text.Length
      $left = 0
      if ($pad -gt 0) { $left = [int][math]::Floor($pad / 2) }
      $out += ((' ' * $left) + $text)
    }
    else { $out += ('  ' + $line) }
  }
  return (($out -join "`n") + "`n")
}

function EncodeSegment([string]$text) {
  $ms = New-Object System.IO.MemoryStream
  $prefix = [byte[]](0x1B,0x74,0x04,0x1B,0x4D,0x00,0x12)
  $ms.Write($prefix, 0, $prefix.Length)
  $parts = $text -split "`n"
  foreach ($line in $parts) {
    if ($line.Trim() -eq '<<TITLE>>') {
      $head = [byte[]](0x12,0x1B,0x4D,0x00,0x1B,0x45,0x01,0x1D,0x21,0x11)
      $ms.Write($head, 0, $head.Length)
      $title = $script:Cp860.GetBytes("     ATUAL PECAS`n")
      $ms.Write($title, 0, $title.Length)
      $tail = [byte[]](0x1D,0x21,0x00,0x1B,0x45,0x00,0x0A)
      $ms.Write($tail, 0, $tail.Length)
    } else {
      $bytes = $script:Cp860.GetBytes($line + "`n")
      $ms.Write($bytes, 0, $bytes.Length)
    }
  }
  return ,$ms.ToArray()
}

function BuildCouponBytes($payload) {
  $cliText = GetViaText $payload 'CLIENTE'
  $lojaText = GetViaText $payload 'LOJA'
  $ms = New-Object System.IO.MemoryStream
  $prologue = [byte[]](0x1D,0xF9,0x20,0x31,0x1B,0x40)
  $ms.Write($prologue, 0, $prologue.Length)
  [byte[]]$cli = EncodeSegment $cliText
  $ms.Write($cli, 0, $cli.Length)
  $feed = [byte[]](0x0A,0x0A,0x0A)
  $ms.Write($feed, 0, $feed.Length)
  $cutPartial = [byte[]](0x1D,0x56,0x01)
  $ms.Write($cutPartial, 0, $cutPartial.Length)
  [byte[]]$loja = EncodeSegment $lojaText
  $ms.Write($loja, 0, $loja.Length)
  $ms.Write($feed, 0, $feed.Length)
  $cutTotal = [byte[]](0x1D,0x56,0x00)
  $ms.Write($cutTotal, 0, $cutTotal.Length)
  return ,$ms.ToArray()
}

function SendSerialBytes([string]$portName, [byte[]]$bytes) {
  $lastError = $null
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    $serial = $null
    try {
      $serial = New-Object System.IO.Ports.SerialPort
      $serial.PortName = $portName
      $serial.BaudRate = 115200
      $serial.DataBits = 8
      $serial.Parity = [System.IO.Ports.Parity]::None
      $serial.StopBits = [System.IO.Ports.StopBits]::One
      $serial.Handshake = [System.IO.Ports.Handshake]::None
      $serial.DtrEnable = $true
      $serial.RtsEnable = $true
      $serial.WriteTimeout = 15000
      $serial.Open()
      Start-Sleep -Milliseconds 250
      $serial.Write($bytes, 0, $bytes.Length)
      $serial.BaseStream.Flush()
      Start-Sleep -Milliseconds 500
      return
    } catch {
      $lastError = $_.Exception.Message
      Start-Sleep -Milliseconds 500
    } finally {
      if ($serial -and $serial.IsOpen) {
        try { $serial.Close() } catch { }
      }
    }
  }
  throw $lastError
}

function InitializeRawPrinter {
  if ($script:RawPrinterLoaded) { return }
  $source = @'
using System;
using System.Runtime.InteropServices;
public static class AtualRawPrinter {
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
  public struct DOC_INFO_1 {
    [MarshalAs(UnmanagedType.LPWStr)] public string pDocName;
    [MarshalAs(UnmanagedType.LPWStr)] public string pOutputFile;
    [MarshalAs(UnmanagedType.LPWStr)] public string pDatatype;
  }
  [DllImport("winspool.drv", SetLastError = true, CharSet = CharSet.Unicode)]
  public static extern bool OpenPrinter(string pPrinterName, out IntPtr phPrinter, IntPtr pDefault);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool ClosePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true, CharSet = CharSet.Unicode)]
  public static extern int StartDocPrinter(IntPtr hPrinter, int Level, ref DOC_INFO_1 pDocInfo);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool EndDocPrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool StartPagePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool EndPagePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool WritePrinter(IntPtr hPrinter, IntPtr pBytes, int dwCount, out int dwWritten);

  public static bool Send(string printerName, byte[] data) {
    IntPtr h = IntPtr.Zero;
    IntPtr p = IntPtr.Zero;
    int written = 0;
    try {
      if (!OpenPrinter(printerName, out h, IntPtr.Zero)) return false;
      DOC_INFO_1 di = new DOC_INFO_1();
      di.pDocName = "Atual Pecas Cupom";
      di.pOutputFile = null;
      di.pDatatype = "RAW";
      if (StartDocPrinter(h, 1, ref di) == 0) return false;
      if (!StartPagePrinter(h)) { EndDocPrinter(h); return false; }
      p = Marshal.AllocHGlobal(data.Length);
      Marshal.Copy(data, 0, p, data.Length);
      bool ok = WritePrinter(h, p, data.Length, out written) && written == data.Length;
      EndPagePrinter(h);
      EndDocPrinter(h);
      return ok;
    } finally {
      if (p != IntPtr.Zero) Marshal.FreeHGlobal(p);
      if (h != IntPtr.Zero) ClosePrinter(h);
    }
  }
}
'@
  Add-Type -TypeDefinition $source -Language CSharp
  $script:RawPrinterLoaded = $true
}

function GetPrivateScanHosts {
  $hosts = New-Object System.Collections.Generic.List[string]
  $seen = @{}
  $addSubnet = {
    param([string]$ip)
    if ($ip -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[0-1])\.)') { return }
    $oct = $ip.Split('.')
    if ($oct.Count -ne 4) { return }
    $base = $oct[0] + '.' + $oct[1] + '.' + $oct[2]
    for ($n = 1; $n -le 254; $n++) {
      $h = $base + '.' + $n
      if ($h -ne $ip -and -not $seen.ContainsKey($h)) {
        $seen[$h] = $true
        [void]$hosts.Add($h)
      }
    }
  }
  $foundAny = $false
  try {
    $routes = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -AddressFamily IPv4 -ErrorAction Stop
    $ifIndexes = @($routes | Select-Object -ExpandProperty InterfaceIndex -Unique)
    foreach ($idx in $ifIndexes) {
      $addrs = Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue
      foreach ($a in $addrs) {
        if ($a.IPAddress -match '^127\.' -or $a.IPAddress -match '^169\.254\.') { continue }
        $foundAny = $true
        & $addSubnet ([string]$a.IPAddress)
      }
    }
  } catch { }
  if (-not $foundAny) {
    try {
      $nics = Get-CimInstance Win32_NetworkAdapterConfiguration -ErrorAction Stop | Where-Object { $_.IPEnabled -and $_.DefaultIPGateway }
      foreach ($nic in $nics) {
        foreach ($ip in @($nic.IPAddress)) {
          if ([string]$ip -match '^127\.' -or [string]$ip -match '^169\.254\.') { continue }
          & $addSubnet ([string]$ip)
        }
      }
    } catch { }
  }
  $arr = $hosts.ToArray()
  if ($arr.Length -gt 510) { $arr = $arr[0..509] }
  return $arr
}

function Initialize-NetworkScanner {
  if ($script:NetScannerLoaded) { return }
  $src = @'
using System;
using System.Collections.Concurrent;
using System.Net.Sockets;
using System.Threading.Tasks;
public static class AtualNetScan {
  public static string[] Scan(string[] hosts, int port, int timeoutMs) {
    var results = new ConcurrentBag<string>();
    Parallel.ForEach(hosts, new ParallelOptions { MaxDegreeOfParallelism = 64 }, delegate(string host) {
      try {
        using (var client = new TcpClient()) {
          var task = client.ConnectAsync(host, port);
          if (task.Wait(timeoutMs) && client.Connected) results.Add(host);
        }
      } catch { }
    });
    var arr = results.ToArray();
    Array.Sort(arr, StringComparer.Ordinal);
    return arr;
  }
}
'@
  Add-Type -TypeDefinition $src -Language CSharp
  $script:NetScannerLoaded = $true
}

function Find-NetworkHosts([string[]]$hosts, [int]$port, [int]$timeoutMs) {
  if (-not $hosts -or $hosts.Length -eq 0) { return @() }
  Initialize-NetworkScanner
  return @([AtualNetScan]::Scan($hosts, $port, $timeoutMs))
}

if ($ScanNetwork) {
  $items = @()
  try {
    $hosts = @(GetPrivateScanHosts)
    $found = @(Find-NetworkHosts $hosts 9100 220)
    foreach ($ip in $found) {
      $items += [ordered]@{ name = ('Impressora de rede ' + $ip); port = ($ip + ':9100'); default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
    }
    if ($ScanResultFile) {
      $json = if ($items.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($items) -Depth 6 -Compress }
      [IO.File]::WriteAllText($ScanResultFile, $json)
    }
    exit 0
  } catch {
    if ($ScanResultFile) { try { [IO.File]::WriteAllText($ScanResultFile, '[]') } catch { } }
    exit 1
  }
}

if ($PrintBytes -or $ResultFile) {
  try {
    if (-not $PrintBytes) { throw 'modo de impressao sem arquivo de bytes' }
    if (-not (Test-Path -LiteralPath $PrintBytes)) { throw 'arquivo de bytes ausente' }
    [byte[]]$data = [IO.File]::ReadAllBytes($PrintBytes)
    if ($PrinterKind -eq 'serial') {
      SendSerialBytes $PrinterPort $data
    } elseif ($PrinterKind -eq 'network') {
      if ($PrinterPort -notmatch '^([^:\s]+):(\d{1,5})$') { throw ('endereco de rede invalido: ' + $PrinterPort) }
      $netHost = $Matches[1]
      $netPort = [int]$Matches[2]
      $client = New-Object System.Net.Sockets.TcpClient
      try {
        $iar = $client.BeginConnect($netHost, $netPort, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(5000)) { throw ('timeout ao conectar em ' + $PrinterPort) }
        $client.EndConnect($iar)
        $stream = $client.GetStream()
        $stream.Write($data, 0, $data.Length)
        $stream.Flush()
        Start-Sleep -Milliseconds 500
      } finally {
        try { $client.Close() } catch { }
      }
    } else {
      if (-not $PrinterName) { throw 'impressora Windows nao informada' }
      $script:RawPrinterLoaded = $false
      InitializeRawPrinter
      $ok = [AtualRawPrinter]::Send($PrinterName, $data)
      if (-not $ok) { throw ('falha na fila Windows: ' + $PrinterName) }
    }
    if ($ResultFile) { [IO.File]::WriteAllText($ResultFile, 'OK') }
    exit 0
  } catch {
    if ($ResultFile) {
      try { [IO.File]::WriteAllText($ResultFile, 'ERRO: ' + $_.Exception.Message) } catch { }
    }
    exit 1
  }
}

if ($TestPayload) {
  $payload = Get-Content -LiteralPath $TestPayload -Raw -Encoding UTF8 | ConvertFrom-Json
  $bytes = BuildCouponBytes $payload
  $outPath = $TestPayload + '.bin'
  [IO.File]::WriteAllBytes($outPath, [byte[]]$bytes)
  $sha = [Security.Cryptography.SHA256]::Create()
  $hash = ($sha.ComputeHash([byte[]]$bytes) | ForEach-Object { $_.ToString('x2') }) -join ''
  Write-Host ("RENDER bytes={0} sha256={1} file={2}" -f $bytes.Length, $hash, $outPath)
  exit 0
}

$script:ConfigPath = Join-Path $script:ScriptDir 'config.json'
$script:LogPath = Join-Path $script:ScriptDir 'agente.log'
$script:Headers = $null
$script:BaseUrl = ''
$script:RawPrinterLoaded = $false
$script:LastDiagnostic = ''
$script:LastEnvironment = ''
$script:LastEnvAt = [DateTime]::MinValue
$script:LoopCount = 0
$script:AdaptivePollSeconds = 2
$script:LastTestPrintId = ''
$script:PendingTestResult = $null

function LogLine([string]$message) {
  try {
    if ((Test-Path $script:LogPath) -and ((Get-Item $script:LogPath).Length -gt 1048576)) {
      Move-Item -Force $script:LogPath ($script:LogPath + '.old')
    }
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -LiteralPath $script:LogPath -Value ("[" + $stamp + "] " + $message) -Encoding UTF8
  } catch { }
}

function SetDiagnostic([string]$message) {
  $text = [string]$message
  if ($text.Length -gt 420) { $text = $text.Substring(0, 420) }
  $script:LastDiagnostic = $text
  LogLine $text
}

function ApiCall([string]$method, [string]$path, $body = $null) {
  $uri = $script:BaseUrl.TrimEnd('/') + $path
  $request = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($uri)
  $request.Method = $method
  $request.Timeout = 15000
  $request.ReadWriteTimeout = 15000
  $request.Accept = 'application/json'
  $request.UserAgent = 'AtualPecasAgente/20261231.15'
  if ($script:Headers -and $script:Headers.ContainsKey('Authorization')) {
    $request.Headers['Authorization'] = [string]$script:Headers['Authorization']
  }
  if ($null -ne $body) {
    $json = ($body | ConvertTo-Json -Depth 8 -Compress)
    [byte[]]$payloadBytes = [Text.Encoding]::UTF8.GetBytes($json)
    $request.ContentType = 'application/json; charset=utf-8'
    $request.ContentLength = $payloadBytes.Length
    $reqStream = $request.GetRequestStream()
    try { $reqStream.Write($payloadBytes, 0, $payloadBytes.Length) } finally { $reqStream.Close() }
  }
  try {
    $response = $request.GetResponse()
    try {
      $reader = New-Object System.IO.StreamReader($response.GetResponseStream(), [Text.Encoding]::UTF8)
      $content = $reader.ReadToEnd()
      $reader.Close()
    } finally {
      $response.Close()
    }
    if ([string]::IsNullOrWhiteSpace($content)) { return $null }
    return ($content | ConvertFrom-Json)
  } catch [System.Net.WebException] {
    $status = 0
    $detail = $_.Exception.Message
    try {
      if ($_.Exception.Response) {
        $status = [int]$_.Exception.Response.StatusCode
        $reader = New-Object System.IO.StreamReader($_.Exception.Response.GetResponseStream(), [Text.Encoding]::UTF8)
        $detail = $reader.ReadToEnd()
        $reader.Close()
        $_.Exception.Response.Close()
      }
    } catch { }
    throw ('HTTP ' + $status + ': ' + $detail)
  }
}

function GetDetectedPrinters {
  $found = New-Object System.Collections.ArrayList

  try {
    $printers = Get-CimInstance Win32_Printer -ErrorAction Stop
    foreach ($p in $printers) {
      $name = [string]$p.Name
      if ([string]::IsNullOrWhiteSpace($name)) { continue }
      if ($name -match '(?i)pdf|xps|onenote|fax|portprompt|file:|nul:') { continue }
      $port = ''
      if ($null -ne $p.PortName) { $port = [string]$p.PortName }
      if ([string]::IsNullOrWhiteSpace($port)) { continue }
      $offline = $false
      try { if ($p.WorkOffline) { $offline = $true } } catch { }
      try {
        $printerStatus = [int]$p.PrinterStatus
        if ($printerStatus -eq 6 -or $printerStatus -eq 7) { $offline = $true }
      } catch { }
      $default = $false
      try { if ($p.Default) { $default = $true } } catch { }
      [void]$found.Add([ordered]@{
        name = $name
        port = $port
        default = $default
        offline = $offline
        kind = 'spooler'
        hardware_id = ''
      })
    }
  } catch {
    LogLine ('Erro ao listar impressoras Windows: ' + $_.Exception.Message)
  }

  try {
    $devices = Get-CimInstance Win32_PnPEntity -ErrorAction Stop | Where-Object { $_.Name -and ($_.Name -match '\((COM\d+)\)') }
    foreach ($dev in $devices) {
      $name = [string]$dev.Name
      $deviceId = [string]$dev.DeviceID
      $isBema = ($deviceId -match '(?i)VID_0B1B') -or ($name -match '(?i)Bematech|MP-?4200|USB Serial Device')
      if (-not $isBema) { continue }
      $port = ''
      if ($name -match '\((COM\d+)\)') { $port = $Matches[1] }
      if (-not $port) { continue }
      $friendly = $name
      if ($name -notmatch '(?i)Bematech|MP-?4200') { $friendly = 'Bematech MP-4200 TH (' + $port + ')' }
      $offline = $false
      try { if ($dev.Status -and ([string]$dev.Status -ne 'OK')) { $offline = $true } } catch { }
      try { if ($null -ne $dev.ConfigManagerErrorCode -and ([int]$dev.ConfigManagerErrorCode -ne 0)) { $offline = $true } } catch { }
      [void]$found.Add([ordered]@{
        name = $friendly
        port = $port
        default = $false
        offline = $offline
        kind = 'serial'
        hardware_id = $deviceId
      })
    }
  } catch {
    LogLine ('Erro ao listar portas COM: ' + $_.Exception.Message)
  }

  $seen = @{}
  $out = @()
  foreach ($item in $found) {
    $key = [string]$item.kind + '|' + [string]$item.name + '|' + [string]$item.port
    if (-not $seen.ContainsKey($key)) {
      $seen[$key] = $true
      $out += $item
    }
  }
  return $out
}

function AddCandidate($list, $seen, $printer) {
  if ($null -eq $printer) { return }
  $key = [string]$printer.kind + '|' + [string]$printer.name + '|' + [string]$printer.port
  if (-not $seen.ContainsKey($key)) {
    $seen[$key] = $true
    [void]$list.Add($printer)
  }
}

function GetPrintCandidates($selection, $printers) {
  $result = New-Object System.Collections.ArrayList
  $seen = @{}
  $selected = $null
  if ($selection.mode -eq 'default') {
    foreach ($p in $printers) {
      if ($p.kind -eq 'spooler' -and $p.default) { $selected = $p; break }
    }
  } else {
    foreach ($p in $printers) {
      if ([string]$p.name -eq [string]$selection.name -and [string]$p.port -eq [string]$selection.port) { $selected = $p; break }
    }
    if (-not $selected) {
      foreach ($p in $printers) {
        if ([string]$p.port -eq [string]$selection.port) { $selected = $p; break }
      }
    }
    if (-not $selected -and ([string]$selection.port -match '^\d{1,3}(\.\d{1,3}){3}:\d+$')) {
      $selected = [pscustomobject]@{ name = [string]$selection.name; port = [string]$selection.port; default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
    }
  }
  AddCandidate $result $seen $selected

  $ports = @()
  if ($selected) { $ports += [string]$selected.port }
  if ($selection.port) { $ports += [string]$selection.port }
  foreach ($port in $ports) {
    if ($port -match '^COM\d+$') {
      $altPort = 'Bematech_' + $port + ':'
      foreach ($p in $printers) {
        if ($p.kind -eq 'spooler' -and ([string]$p.port -eq $altPort -or [string]$p.port -match [regex]::Escape($port))) {
          AddCandidate $result $seen $p
        }
      }
    } elseif ($port -match '(?i)(COM\d+)') {
      $com = $Matches[1].ToUpper()
      foreach ($p in $printers) {
        if ($p.kind -eq 'serial' -and ([string]$p.port).ToUpper() -eq $com) {
          AddCandidate $result $seen $p
        }
      }
    }
  }
  if ($result.Count -eq 0 -and -not ($selected -and [string]$selected.kind -eq 'network')) {
    foreach ($p in $printers) {
      if ($p.kind -eq 'spooler' -and $p.default) { AddCandidate $result $seen $p }
    }
    foreach ($p in $printers) {
      if ($p.kind -eq 'serial') { AddCandidate $result $seen $p }
    }
  }
  return $result.ToArray()
}

function QuoteArg([string]$value) {
  return '"' + ([string]$value -replace '"', '\"') + '"'
}

function Invoke-PrintIsolated([byte[]]$bytes, $candidates) {
  $tmpDir = [IO.Path]::GetTempPath()
  $id = [guid]::NewGuid().ToString('N')
  $bin = Join-Path $tmpDir ('atualpecas_' + $id + '.bin')
  [IO.File]::WriteAllBytes($bin, $bytes)
  $lastError = 'Nenhuma impressora compativel disponivel'
  foreach ($target in $candidates) {
    $resultFile = Join-Path $tmpDir ('atualpecas_' + $id + '_res.txt')
    $outLog = Join-Path $tmpDir ('atualpecas_' + $id + '_out.txt')
    $errLog = Join-Path $tmpDir ('atualpecas_' + $id + '_err.txt')
    foreach ($f in @($resultFile, $outLog, $errLog)) {
      if (Test-Path -LiteralPath $f) { Remove-Item -Force -LiteralPath $f -ErrorAction SilentlyContinue }
    }
    $argLine = @(
      '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
      '-File', (QuoteArg $script:ScriptPath),
      '-PrintBytes', (QuoteArg $bin),
      '-PrinterKind', (QuoteArg ([string]$target.kind)),
      '-PrinterName', (QuoteArg ([string]$target.name)),
      '-PrinterPort', (QuoteArg ([string]$target.port)),
      '-ResultFile', (QuoteArg $resultFile)
    ) -join ' '
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $argLine -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
    $finished = $false
    try { $finished = $proc.WaitForExit(20000) } catch { $finished = $false }
    if (-not $finished) {
      try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
      $lastError = 'tempo limite ao imprimir em ' + [string]$target.kind + ' ' + [string]$target.name
      LogLine ('TIMEOUT ' + $lastError)
      foreach ($f in @($resultFile, $outLog, $errLog)) { Remove-Item -Force -LiteralPath $f -ErrorAction SilentlyContinue }
      continue
    }
    $res = ''
    if (Test-Path -LiteralPath $resultFile) {
      try { $res = ([IO.File]::ReadAllText($resultFile)).Trim() } catch { }
    }
    $errText = ''
    if (Test-Path -LiteralPath $errLog) {
      try { $errText = ([IO.File]::ReadAllText($errLog)).Trim() } catch { }
    }
    $outText = ''
    if (Test-Path -LiteralPath $outLog) {
      try { $outText = ([IO.File]::ReadAllText($outLog)).Trim() } catch { }
    }
    foreach ($f in @($resultFile, $outLog, $errLog)) { Remove-Item -Force -LiteralPath $f -ErrorAction SilentlyContinue }
    if ($res -eq 'OK') {
      Remove-Item -Force -LiteralPath $bin -ErrorAction SilentlyContinue
      return $target
    }
    if ($res -and $res -ne 'INICIADO') {
      $lastError = $res
    } elseif ($errText) {
      $lastError = 'stderr: ' + $errText
    } elseif ($outText) {
      $lastError = 'saida: ' + $outText
    } elseif ($res -eq 'INICIADO') {
      $lastError = 'processo filho iniciou mas nao concluiu'
    } else {
      $lastError = 'processo de impressao sem resposta'
    }
    LogLine ('Falha em ' + [string]$target.kind + ' ' + [string]$target.name + ' ' + [string]$target.port + ': ' + $lastError)
  }
  Remove-Item -Force -LiteralPath $bin -ErrorAction SilentlyContinue
  throw $lastError
}

function GetEnvironmentReport {
  $lines = @()
  try {
    $psv = [string]$PSVersionTable.PSVersion
    $os = ([System.Environment]::OSVersion.VersionString) -replace '\|', '/'
    $arch = if ([Environment]::Is64BitOperatingSystem) { '64bit' } else { '32bit' }
    $lines += ('SYS|ps=' + $psv + '|os=' + $os + '|arch=' + $arch + '|user=' + [string]$env:USERNAME + '|machine=' + [string]$env:COMPUTERNAME)
  } catch { $lines += ('SYS_ERRO|' + $_.Exception.Message) }
  try {
    $sp = Get-Service -Name Spooler -ErrorAction Stop
    $lines += ('SPOOLER|status=' + [string]$sp.Status + '|start=' + [string]$sp.StartType)
  } catch { $lines += ('SPOOLER_ERRO|' + $_.Exception.Message) }
  try {
    $probe = Join-Path ([IO.Path]::GetTempPath()) ('atualpecas_probe_' + [guid]::NewGuid().ToString('N') + '.tmp')
    [IO.File]::WriteAllText($probe, 'ok')
    $probeText = [IO.File]::ReadAllText($probe)
    Remove-Item -Force -LiteralPath $probe -ErrorAction SilentlyContinue
    $writable = ($probeText -eq 'ok')
    $lines += ('TEMP|writable=' + [string]$writable + '|path=' + [IO.Path]::GetTempPath())
  } catch { $lines += ('TEMP|writable=False|erro=' + ($_.Exception.Message -replace '\|', '/')) }
  try {
    $ports = [IO.Ports.SerialPort]::GetPortNames()
    $lines += ('PORTNAMES|' + ($ports -join ','))
  } catch { $lines += ('PORTNAMES_ERRO|' + $_.Exception.Message) }
  try {
    $devs = Get-CimInstance Win32_PnPEntity -ErrorAction Stop | Where-Object {
      $_.Name -match '\(COM\d+\)|Bematech|MP-?4200' -or $_.DeviceID -match 'VID_0B1B'
    }
    foreach ($d in $devs) {
      $lines += ('PNP|' + [string]$d.Name + '|status=' + [string]$d.Status + '|err=' + [string]$d.ConfigManagerErrorCode + '|svc=' + [string]$d.Service + '|id=' + [string]$d.DeviceID)
    }
  } catch { $lines += ('PNP_ERRO|' + $_.Exception.Message) }
  try {
    $drivers = Get-CimInstance Win32_PnPSignedDriver -ErrorAction Stop | Where-Object { $_.DeviceID -match 'VID_0B1B' -or $_.DeviceName -match 'Bematech|MP-?4200' }
    foreach ($d in $drivers) {
      $lines += ('DRV|' + [string]$d.DeviceName + '|provider=' + [string]$d.DriverProviderName + '|ver=' + [string]$d.DriverVersion + '|inf=' + [string]$d.InfName + '|date=' + [string]$d.DriverDate + '|id=' + [string]$d.DeviceID)
    }
  } catch { $lines += ('DRV_ERRO|' + $_.Exception.Message) }
  try {
    $printers = Get-CimInstance Win32_Printer -ErrorAction Stop | Where-Object { $_.Name -eq 'MP-4200 TH' -or $_.Default -or $_.PortName -match 'COM3|Bematech' }
    foreach ($p in $printers) {
      $lines += ('PRN|' + [string]$p.Name + '|driver=' + [string]$p.DriverName + '|port=' + [string]$p.PortName + '|default=' + [string]$p.Default + '|offline=' + [string]$p.WorkOffline + '|pstatus=' + [string]$p.PrinterStatus + '|pstate=' + [string]$p.PrinterState + '|ext=' + [string]$p.ExtendedPrinterStatus + '|shared=' + [string]$p.Shared)
    }
  } catch { $lines += ('PRN_ERRO|' + $_.Exception.Message) }
  try {
    $jobs = Get-CimInstance Win32_PrintJob -ErrorAction SilentlyContinue
    if ($jobs) {
      foreach ($j in $jobs) {
        $lines += ('JOB|' + [string]$j.Name + '|doc=' + [string]$j.Document + '|status=' + [string]$j.JobStatus + '|mask=' + [string]$j.StatusMask + '|pages=' + [string]$j.TotalPages + '/' + [string]$j.PagesPrinted + '|size=' + [string]$j.Size + '|owner=' + [string]$j.Owner)
      }
    } else { $lines += 'JOB|nenhum' }
  } catch { $lines += ('JOB_ERRO|' + $_.Exception.Message) }
  try {
    $events = Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-PrintService/Admin'; StartTime = (Get-Date).AddHours(-3) } -MaxEvents 5 -ErrorAction Stop
    foreach ($e in $events) {
      $msg = ([string]$e.Message) -replace "`r", ' ' -replace "`n", ' '
      if ($msg.Length -gt 220) { $msg = $msg.Substring(0, 220) }
      $lines += ('EVT|' + $e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss') + '|id=' + [string]$e.Id + '|' + [string]$e.LevelDisplayName + '|' + $msg)
    }
  } catch { $lines += ('EVT|sem eventos ou sem permissao: ' + $_.Exception.Message) }
  $text = ($lines -join "`n")
  if ($text.Length -gt 7600) { $text = $text.Substring(0, 7600) }
  return $text
}

function Invoke-NetworkScanChild {
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ('atualpecas_scan_' + [guid]::NewGuid().ToString('N') + '.json')
  $argLine = @(
    '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
    '-File', (QuoteArg $script:ScriptPath),
    '-ScanNetwork', '-ScanResultFile', (QuoteArg $tmp)
  ) -join ' '
  $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $argLine -WindowStyle Hidden -PassThru
  $finished = $false
  try { $finished = $proc.WaitForExit(30000) } catch { $finished = $false }
  if (-not $finished) {
    try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
    LogLine 'Varredura de rede: tempo limite'
    Remove-Item -Force -LiteralPath $tmp -ErrorAction SilentlyContinue
    return @()
  }
  $out = @()
  if (Test-Path -LiteralPath $tmp) {
    try {
      $raw = Get-Content -LiteralPath $tmp -Raw -Encoding UTF8 | ConvertFrom-Json
      foreach ($it in @($raw)) {
        if ($it -and $it.port) {
          $out += [ordered]@{ name = [string]$it.name; port = [string]$it.port; default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
        }
      }
    } catch { LogLine ('Erro lendo varredura de rede: ' + $_.Exception.Message) }
    Remove-Item -Force -LiteralPath $tmp -ErrorAction SilentlyContinue
  }
  return $out
}

function Invoke-TestPrint($testPrint) {
  if (-not $testPrint -or -not $testPrint.payload) { throw 'solicitacao de teste sem payload' }
  $target = [ordered]@{
    name = [string]$testPrint.name
    port = [string]$testPrint.port
    kind = [string]$testPrint.kind
    default = $false
    offline = $false
    hardware_id = ''
  }
  $bytes = BuildCouponBytes $testPrint.payload
  Invoke-PrintIsolated ([byte[]]$bytes) @($target)
  return $target
}

function Invoke-SelfUpdate($response) {
  try {
    if (-not $response) { return $false }
    $newVersion = [string]$response.agent_version
    if (-not $newVersion -or $newVersion -eq $script:AgentVersion -or -not $response.agent_update) { return $false }
    $gz = [Convert]::FromBase64String([string]$response.agent_update)
    $inMs = New-Object IO.MemoryStream(,$gz)
    $gzs = New-Object IO.Compression.GZipStream($inMs, [IO.Compression.CompressionMode]::Decompress)
    $outMs = New-Object IO.MemoryStream
    $gzs.CopyTo($outMs)
    [byte[]]$newBytes = $outMs.ToArray()
    if ($newBytes.Length -lt 2000) { LogLine 'Atualizacao recebida invalida'; return $false }
    $newPath = Join-Path $script:ScriptDir 'agente.new.ps1'
    [IO.File]::WriteAllBytes($newPath, $newBytes)
    $escNew = $newPath.Replace("'", "''")
    $escScript = $script:ScriptPath.Replace("'", "''")
    $vbsPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\AtualPecasAgente.vbs'
    $restart = ''
    if (Test-Path -LiteralPath $vbsPath) {
      $escVbs = $vbsPath.Replace("'", "''")
      $quote = [char]34
      $restart = "Start-Process -FilePath 'wscript.exe' -ArgumentList '" + $quote + $escVbs + $quote + "'"
    } else {
      $restart = "Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File','" + $escScript + "') -WindowStyle Hidden"
    }
    $updaterPath = Join-Path $script:ScriptDir 'update-agent.ps1'
    $updater = "Start-Sleep -Seconds 2`r`n" +
      "Move-Item -Force -LiteralPath '" + $escNew + "' -Destination '" + $escScript + "'`r`n" +
      $restart + "`r`n"
    Set-Content -LiteralPath $updaterPath -Value $updater -Encoding ASCII
    $updArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ' + (QuoteArg $updaterPath)
    Start-Process -FilePath 'powershell.exe' -ArgumentList $updArgs -WindowStyle Hidden
    LogLine ('Atualizacao agendada para versao ' + $newVersion)
    return $true
  } catch {
    LogLine ('Erro ao aplicar atualizacao: ' + $_.Exception.Message)
    return $false
  }
}

if (-not (Test-Path -LiteralPath $script:ConfigPath)) {
  LogLine 'config.json ausente; agente encerrando'
  exit 1
}
$config = Get-Content -LiteralPath $script:ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$script:BaseUrl = [string]$config.base_url
$script:Headers = @{ Authorization = ('Bearer ' + [string]$config.token); Accept = 'application/json' }
if (-not $script:BaseUrl -or -not $config.token) {
  LogLine 'configuracao incompleta; agente encerrando'
  exit 1
}

$stationFile = Join-Path $script:ScriptDir 'station.txt'
if (-not (Test-Path -LiteralPath $stationFile)) {
  [IO.File]::WriteAllText($stationFile, [guid]::NewGuid().ToString())
}
$station = ([string](Get-Content -LiteralPath $stationFile -Raw)).Trim()
$label = ''
if ($config.label) { $label = [string]$config.label }
if (-not $label) { $label = [string]$env:COMPUTERNAME }
$pollSeconds = 2
if ($config.poll_seconds) { $pollSeconds = [int]$config.poll_seconds }
if ($pollSeconds -lt 1) { $pollSeconds = 1 }
if ($pollSeconds -gt 2) { $pollSeconds = 2 }
$script:AdaptivePollSeconds = $pollSeconds
$script:NetworkFile = Join-Path $script:ScriptDir 'network_printers.json'
$script:ManualNetworkFile = Join-Path $script:ScriptDir 'manual_network_printers.json'
$script:NetworkRequestFile = Join-Path $script:ScriptDir 'network_scan_request.txt'
$script:NetworkPrinters = @()
$script:ManualNetworkPrinters = @()
$script:LastScanRequest = ''
if (Test-Path -LiteralPath $script:NetworkFile) {
  try {
    $rawNet = Get-Content -LiteralPath $script:NetworkFile -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($it in @($rawNet)) {
      if ($it -and $it.port) {
        $script:NetworkPrinters += [ordered]@{ name = [string]$it.name; port = [string]$it.port; default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
      }
    }
  } catch { }
}
if (Test-Path -LiteralPath $script:ManualNetworkFile) {
  try {
    $rawManual = Get-Content -LiteralPath $script:ManualNetworkFile -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($it in @($rawManual)) {
      if ($it -and $it.port) {
        $script:ManualNetworkPrinters += [ordered]@{ name = [string]$it.name; port = [string]$it.port; default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
      }
    }
  } catch { }
}
if (Test-Path -LiteralPath $script:NetworkRequestFile) {
  try { $script:LastScanRequest = ([string](Get-Content -LiteralPath $script:NetworkRequestFile -Raw)).Trim() } catch { }
}

$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\AtualPecasAgenteImpressao', [ref]$createdNew)
if (-not $createdNew) {
  LogLine 'Ja existe um agente em execucao neste computador'
  exit 0
}

LogLine ('Agente iniciado versao=' + $script:AgentVersion + ' station=' + $station + ' label=' + $label)
while ($true) {
  $selectedHere = $false
  try {
    $printers = @(GetDetectedPrinters)
    $networkCandidates = @($script:NetworkPrinters) + @($script:ManualNetworkPrinters)
    foreach ($np in $networkCandidates) {
      $existsNet = $false
      foreach ($p in $printers) {
        if ([string]$p.kind -eq 'network' -and [string]$p.port -eq [string]$np.port) { $existsNet = $true; break }
      }
      if (-not $existsNet) { $printers += $np }
    }
    $nowDate = Get-Date
    if (-not $script:LastEnvironment -or (($nowDate - $script:LastEnvAt).TotalSeconds -ge 60)) {
      try { $script:LastEnvironment = GetEnvironmentReport } catch { $script:LastEnvironment = 'ENV_ERRO: ' + $_.Exception.Message }
      $script:LastEnvAt = $nowDate
    }
    $script:LoopCount++
    $inventory = [ordered]@{
      station = $station
      label = $label
      agent_version = $script:AgentVersion
      diagnostics = $script:LastDiagnostic
      environment = $script:LastEnvironment
      printers = @($printers)
      test_print_result = $script:PendingTestResult
    }
    $response = ApiCall 'POST' '/api/print-agent/native/windows' $inventory
    if ($script:PendingTestResult) { $script:PendingTestResult = $null }
    if (Invoke-SelfUpdate $response) { exit 0 }
    if ($response -and $response.poll_seconds) {
      try {
        $rp = [int]$response.poll_seconds
        if ($rp -lt 2) { $rp = 2 }
        if ($rp -gt 30) { $rp = 30 }
        $script:AdaptivePollSeconds = $rp
      } catch { }
    }
    if ($response -and $response.test_print -and $response.test_print.id) {
      $tp = $response.test_print
      $tpId = [string]$tp.id
      if ($tpId -and $tpId -ne $script:LastTestPrintId) {
        $script:LastTestPrintId = $tpId
        LogLine ('Teste de impressao recebido id=' + $tpId + ' impressora=' + [string]$tp.name + ' ' + [string]$tp.port)
        try {
          $target = Invoke-TestPrint $tp
          $script:PendingTestResult = [ordered]@{
            id = $tpId
            station = $station
            ok = $true
            detail = ('Teste impresso em ' + [string]$target.kind + ' ' + [string]$target.name + ' ' + [string]$target.port)
          }
          SetDiagnostic ('OK: teste de impressao impresso em ' + [string]$target.kind + ' ' + [string]$target.name + ' ' + [string]$target.port)
        } catch {
          $err = [string]$_.Exception.Message
          $script:PendingTestResult = [ordered]@{ id = $tpId; station = $station; ok = $false; detail = $err }
          SetDiagnostic ('ERRO teste de impressao: ' + $err)
          try { $script:LastEnvironment = GetEnvironmentReport; $script:LastEnvAt = Get-Date } catch { }
        }
      }
    }
    if ($response -and $response.scan_request) {
      $reqScan = [string]$response.scan_request
      if ($reqScan -and $reqScan -ne $script:LastScanRequest) {
        LogLine ('Solicitacao de varredura de rede recebida')
        $foundNet = @(Invoke-NetworkScanChild)
        $script:NetworkPrinters = @($foundNet)
        try {
          $jsonNet = if ($script:NetworkPrinters.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($script:NetworkPrinters) -Depth 6 -Compress }
          [IO.File]::WriteAllText($script:NetworkFile, $jsonNet)
        } catch { LogLine ('Erro salvando impressoras de rede: ' + $_.Exception.Message) }
        $script:LastScanRequest = $reqScan
        try { [IO.File]::WriteAllText($script:NetworkRequestFile, $reqScan) } catch { }
        LogLine ('Varredura de rede concluida: ' + $script:NetworkPrinters.Count + ' impressora(s)')
      }
    }
    if ($response -and $null -ne $response.manual_network_printers) {
      $newManual = @()
      foreach ($m in @($response.manual_network_printers)) {
        if (-not $m) { continue }
        $mh = [string]$m.host
        $mp = [string]$m.port
        if (-not $mh -or -not $mp) { continue }
        $mname = [string]$m.name
        if (-not $mname) { $mname = 'Impressora de rede ' + $mh + ':' + $mp }
        $newManual += [ordered]@{ name = $mname; port = ($mh + ':' + $mp); default = $false; offline = $false; kind = 'network'; hardware_id = 'tcp:9100' }
      }
      $sigNew = (($newManual | ForEach-Object { [string]$_.name + '|' + [string]$_.port }) -join ';')
      $sigOld = (($script:ManualNetworkPrinters | ForEach-Object { [string]$_.name + '|' + [string]$_.port }) -join ';')
      if ($sigNew -ne $sigOld) {
        $script:ManualNetworkPrinters = @($newManual)
        try {
          $jsonMan = if ($script:ManualNetworkPrinters.Count -eq 0) { '[]' } else { ConvertTo-Json -InputObject @($script:ManualNetworkPrinters) -Depth 6 -Compress }
          [IO.File]::WriteAllText($script:ManualNetworkFile, $jsonMan)
        } catch { LogLine ('Erro salvando impressoras IP manuais: ' + $_.Exception.Message) }
        LogLine ('Impressoras IP manuais atualizadas: ' + $script:ManualNetworkPrinters.Count)
      }
    }
    $selection = $null
    if ($response) { $selection = $response.selection }
    if ($selection -and ([string]$selection.station -eq $station) -and ([string]$selection.mode -ne 'paused')) {
      $selectedHere = $true
      $q = '?station=' + [uri]::EscapeDataString($station) + '&revision=' + [uri]::EscapeDataString([string]$selection.revision)
      $fastUntil = (Get-Date).AddMilliseconds(1500)
      while ($true) {
        $job = $null
        $stopFast = $false
        try {
          $job = ApiCall 'POST' ('/api/print-agent/native/next' + $q) $null
        } catch {
          $msg = [string]$_.Exception.Message
          if ($msg -notmatch '^HTTP (409|502|503|504):') { SetDiagnostic ('Falha ao consultar fila: ' + $msg) }
          $stopFast = $true
        }
        if ($job -and $job.queue_id) {
          $queueId = [int]$job.queue_id
          $orderNumber = ''
          try { if ($job.order) { $orderNumber = [string]$job.order.order_number } } catch { }
          LogLine ('Cupom recebido queue_id=' + $queueId + ' pedido=' + $orderNumber)
          $printStarted = Get-Date
          $target = $null
          try {
            $bytes = BuildCouponBytes $job
            $candidates = @(GetPrintCandidates $selection $printers)
            $target = Invoke-PrintIsolated ([byte[]]$bytes) $candidates
            $elapsedMs = [int]((Get-Date) - $printStarted).TotalMilliseconds
            $okDetail = 'OK: cupom ' + $orderNumber + ' impresso em ' + [string]$target.kind + ' ' + [string]$target.name + ' ' + [string]$target.port
            $resultBody = @{
              job_id = $queueId; accepted = $true; station = $station; agent_version = $script:AgentVersion
              printer_name = [string]$target.name; printer_port = [string]$target.port
              printer_kind = [string]$target.kind; printer_host = [string]$target.port
              mode = [string]$target.kind; elapsed_ms = $elapsedMs; detail = $okDetail
              order_number = $orderNumber
            }
            $result = ApiCall 'POST' '/api/print-agent/native/result' $resultBody
            SetDiagnostic $okDetail
          } catch {
            $err = [string]$_.Exception.Message
            $elapsedMs = [int]((Get-Date) - $printStarted).TotalMilliseconds
            $failDetail = 'ERRO impressao queue_id=' + $queueId + ': ' + $err
            SetDiagnostic $failDetail
            try { $script:LastEnvironment = GetEnvironmentReport } catch { }
            try {
              $failBody = @{
                job_id = $queueId; accepted = $false; station = $station; agent_version = $script:AgentVersion
                elapsed_ms = $elapsedMs; detail = $failDetail; order_number = $orderNumber
              }
              if ($target) {
                $failBody.printer_name = [string]$target.name
                $failBody.printer_port = [string]$target.port
                $failBody.printer_kind = [string]$target.kind
                $failBody.printer_host = [string]$target.port
                $failBody.mode = [string]$target.kind
              }
              ApiCall 'POST' '/api/print-agent/native/result' $failBody | Out-Null
            } catch {
              LogLine ('ERRO ao confirmar falha queue_id=' + $queueId + ': ' + $_.Exception.Message)
            }
          }
          $fastUntil = (Get-Date).AddMilliseconds(1500)
          continue
        }
        if ($stopFast) { break }
        if ((Get-Date) -ge $fastUntil) { break }
        Start-Sleep -Milliseconds 400
      }
    }
  } catch {
    LogLine ('Ciclo com erro: ' + $_.Exception.Message)
  }
  if ($selectedHere) { Start-Sleep -Milliseconds 120 } else { Start-Sleep -Seconds $script:AdaptivePollSeconds }
}
