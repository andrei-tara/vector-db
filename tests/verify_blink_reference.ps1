param(
    [Parameter(Mandatory)][string] $Binary,
    [Parameter(Mandatory)][string] $Assets,
    [Parameter(Mandatory)][string] $Fixture,
    [Parameter(Mandatory)][string] $Scratch
)

$ErrorActionPreference = 'Stop'
$binaryPath = (Resolve-Path -LiteralPath $Binary).Path
$modelPath = (Resolve-Path -LiteralPath $Assets).Path
$scratchPath = (Resolve-Path -LiteralPath $Scratch).Path
$reference = Get-Content -Raw -LiteralPath $Fixture | ConvertFrom-Json
$packed = Join-Path $scratchPath 'blink.vdbmodel'
$invariant = [Globalization.CultureInfo]::InvariantCulture

function Invoke-VectorDB([string[]] $CliArgs) {
    $output = & $binaryPath @CliArgs
    if ($LASTEXITCODE -ne 0) { throw "Vector DB command failed: $($CliArgs[0])" }
    $output
}

function Confirm-Embedding($model, $sample) {
    $output = @(Invoke-VectorDB -CliArgs @('embed', $model, $sample.text))
    if ($output.Count -ne 1) { throw "Expected one embedding line for '$($sample.text)'" }
    $values = $output[0].Split(',')
    $expected = [Convert]::FromBase64String($sample.embedding_le_f32)
    if ($values.Count -ne $reference.dimensions -or $expected.Length -ne 4 * $values.Count) {
        throw "Unexpected embedding shape for '$($sample.text)'"
    }
    for ($axis = 0; $axis -lt $values.Count; $axis++) {
        $actual = [BitConverter]::SingleToInt32Bits([single]::Parse($values[$axis], $invariant))
        if ($actual -ne [BitConverter]::ToInt32($expected, 4 * $axis)) {
            throw "Rust embedding mismatch at axis $axis for '$($sample.text)' using '$model'"
        }
    }
}

function Confirm-Ranking($snapshot, $model, $query) {
    $rows = @(Invoke-VectorDB -CliArgs @('search-doc-index', $snapshot, $model,
                                         [string]$query.ranked.Count, $query.text))
    if ($rows.Count -ne $query.ranked.Count + 1 -or
        $rows[0] -cne "distance`tsource`tbyte_start`tbyte_end`tpassage") {
        throw "Unexpected ranked output for '$($query.text)'"
    }
    for ($i = 0; $i -lt $query.ranked.Count; $i++) {
        $fields = $rows[$i + 1] -split "`t", 5
        $wanted = $query.ranked[$i]
        if ($fields.Count -ne 5 -or [IO.Path]::GetFileName($fields[1]) -cne $wanted.file -or
            [int]$fields[2] -ne $wanted.byte_start -or [int]$fields[3] -ne $wanted.byte_end -or
            $fields[4] -cne $wanted.passage) {
            throw "Rust ranking mismatch at rank $($i + 1) for '$($query.text)' using '$model'"
        }
        $distance = [double]::Parse($fields[0], $invariant)
        if (-not [double]::IsFinite($distance) -or [Math]::Abs($distance - $wanted.squared_l2) -gt 1e-12) {
            throw "Rust distance mismatch at rank $($i + 1) for '$($query.text)' using '$model'"
        }
    }
}

$documents = foreach ($doc in $reference.documents) {
    $path = Join-Path $scratchPath $doc.file
    [IO.File]::WriteAllText($path, $doc.text, [Text.UTF8Encoding]::new($false))
    $path
}
$emptyPath = Join-Path $scratchPath 'empty-path'
New-Item -ItemType Directory -Path $emptyPath | Out-Null
$originalPath = $env:PATH
try {
    $env:PATH = $emptyPath
    if (Get-Command python.exe, python3.exe, py.exe, rustc.exe, cargo.exe -CommandType Application `
                    -ErrorAction SilentlyContinue) {
        throw 'A Python or Rust executable is visible on the native parity test PATH'
    }
    Invoke-VectorDB -CliArgs @('pack-model', $modelPath, $packed) | Out-Null
    $models = @($modelPath, $packed)
    $snapshots = @((Join-Path $scratchPath 'source.vdbdoc'), (Join-Path $scratchPath 'packed.vdbdoc'))
    $samples = @($reference.documents) + @($reference.queries) + @($reference.edge_cases)
    for ($i = 0; $i -lt $models.Count; $i++) {
        $model = $models[$i]
        $snapshot = $snapshots[$i]
        foreach ($sample in $samples) { Confirm-Embedding $model $sample }
        Invoke-VectorDB -CliArgs (@('index-docs', $snapshot, $model, '128') + $documents) | Out-Null
        foreach ($query in $reference.queries) { Confirm-Ranking $snapshot $model $query }
    }
    if ((Get-FileHash -LiteralPath $snapshots[0]).Hash -ne (Get-FileHash -LiteralPath $snapshots[1]).Hash) {
        throw 'Source and packed Blink indexes differ'
    }
    Write-Output "Both Blink model formats matched $($reference.reference) for $($samples.Count) embeddings and $($reference.queries.Count) ranked queries."
} finally {
    $env:PATH = $originalPath
}
