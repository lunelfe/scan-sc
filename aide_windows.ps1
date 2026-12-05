# Helper: Windows OCR and speech. Reads one JSON command per line on stdin and
# always answers with one JSON line:
#   {"cmd":"ocr","chemin":"..."}  -> {"lignes":[{"texte","x","y","l","h","mots":[{"texte","x","y","l","h"},...]},...],
#                                     "angle":degres ou null,"largeur":n,"hauteur":n}
#   {"cmd":"voix"}                -> {"voix":[{"id","nom","langue","hauteur"},...]}
#   {"cmd":"synth","texte":"...","voix":"id","vitesse":100,"hauteur":0,"fichier":"x.wav"}
#   {"cmd":"convertir","source":"x.mp3","cible":"x.wav"}

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Speech
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType = WindowsRuntime]
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFolder, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.CreationCollisionOption, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Transcoding.MediaTranscoder, Windows.Media.Transcoding, ContentType = WindowsRuntime]
$null = [Windows.Media.Transcoding.PrepareTranscodeResult, Windows.Media.Transcoding, ContentType = WindowsRuntime]
$null = [Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media.MediaProperties, ContentType = WindowsRuntime]
$null = [Windows.Media.MediaProperties.AudioEncodingQuality, Windows.Media.MediaProperties, ContentType = WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

$asTaskProgres = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1'
} | Select-Object -First 1

function Wait-Op($op, [type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait()
    $task.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()

function Read-Image([string]$path) {
    if ($null -eq $engine) { throw "Aucun moteur OCR Windows disponible" }
    $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lignes = New-Object System.Collections.ArrayList
        foreach ($line in $result.Lines) {
            $rects = @($line.Words | ForEach-Object { $_.BoundingRect })
            $x = ($rects | ForEach-Object { $_.X } | Measure-Object -Minimum).Minimum
            $y = ($rects | ForEach-Object { $_.Y } | Measure-Object -Minimum).Minimum
            $x2 = ($rects | ForEach-Object { $_.X + $_.Width } | Measure-Object -Maximum).Maximum
            $y2 = ($rects | ForEach-Object { $_.Y + $_.Height } | Measure-Object -Maximum).Maximum
            $mots = @($line.Words | ForEach-Object {
                $r = $_.BoundingRect
                @{ texte = $_.Text; x = $r.X; y = $r.Y; l = $r.Width; h = $r.Height }
            })
            [void]$lignes.Add(@{ texte = $line.Text; x = $x; y = $y; l = $x2 - $x; h = $y2 - $y; mots = $mots })
        }
        return @{ lignes = $lignes; angle = $result.TextAngle; largeur = $bitmap.PixelWidth; hauteur = $bitmap.PixelHeight }
    } finally {
        $stream.Dispose()
    }
}

$sapi = New-Object System.Speech.Synthesis.SpeechSynthesizer
$onecore = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer

function Get-Voix {
    $liste = New-Object System.Collections.ArrayList
    foreach ($v in [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices) {
        [void]$liste.Add(@{ id = "onecore:" + $v.DisplayName; nom = $v.DisplayName; langue = $v.Language; hauteur = $true })
    }
    foreach ($v in $sapi.GetInstalledVoices()) {
        $i = $v.VoiceInfo
        [void]$liste.Add(@{ id = "sapi:" + $i.Name; nom = $i.Name; langue = $i.Culture.Name; hauteur = $false })
    }
    return , $liste
}

function Invoke-Synth($c) {
    if ($c.voix -like "sapi:*") {
        $sapi.SelectVoice($c.voix.Substring(5))
        $v = [double]$c.vitesse
        $rate = if ($v -ge 100) { ($v - 100) / 10 } else { ($v - 100) / 5 }
        $sapi.Rate = [Math]::Max(-10, [Math]::Min(10, [int]$rate))
        $sapi.SetOutputToWaveFile($c.fichier)
        try { $sapi.Speak($c.texte) } finally { $sapi.SetOutputToNull() }
        return
    }
    $nom = if ($c.voix) { $c.voix.Substring(8) } else { "" }
    $voix = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object { $_.DisplayName -eq $nom } | Select-Object -First 1
    if ($null -ne $voix) { $onecore.Voice = $voix }
    $onecore.Options.SpeakingRate = [double]$c.vitesse / 100
    $onecore.Options.AudioPitch = 1 + [double]$c.hauteur / 100
    $flux = Wait-Op ($onecore.SynthesizeTextToStreamAsync($c.texte)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
    $sortie = [System.IO.File]::Create($c.fichier)
    try { [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($flux).CopyTo($sortie) } finally { $sortie.Dispose() }
}

function Invoke-Convertir($c) {
    $source = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($c.source)) ([Windows.Storage.StorageFile])
    $dossier = Wait-Op ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync([System.IO.Path]::GetDirectoryName($c.cible))) ([Windows.Storage.StorageFolder])
    $cible = Wait-Op ($dossier.CreateFileAsync([System.IO.Path]::GetFileName($c.cible), [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
    $profil = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateWav([Windows.Media.MediaProperties.AudioEncodingQuality]::High)
    $transcodeur = New-Object Windows.Media.Transcoding.MediaTranscoder
    $prepare = Wait-Op ($transcodeur.PrepareFileTranscodeAsync($source, $cible, $profil)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
    if (-not $prepare.CanTranscode) { throw "Conversion audio impossible : $($prepare.FailureReason)" }
    $asTaskProgres.MakeGenericMethod([double]).Invoke($null, @($prepare.TranscodeAsync())).Wait()
}

[Console]::Out.WriteLine("PRET")
[Console]::Out.Flush()

while ($null -ne ($line = [Console]::In.ReadLine())) {
    try {
        $c = $line | ConvertFrom-Json
        switch ($c.cmd) {
            "ocr" { $reponse = Read-Image $c.chemin }
            "voix" { $reponse = @{ voix = (Get-Voix) } }
            "synth" { Invoke-Synth $c; $reponse = @{ ok = $true } }
            "convertir" { Invoke-Convertir $c; $reponse = @{ ok = $true } }
            default { $reponse = @{ erreur = "Commande inconnue" } }
        }
    } catch {
        $reponse = @{ erreur = "$_" }
    }
    [Console]::Out.WriteLine(($reponse | ConvertTo-Json -Compress -Depth 6))
    [Console]::Out.Flush()
}
