param([ValidateSet("Listen","Speak")] [string]$Mode)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
if ($Mode -eq "Listen") {
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new()
    try {
        $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
        $engine.SetInputToDefaultAudioDevice()
        $result = $engine.Recognize([TimeSpan]::FromSeconds(12))
        if ($result -and $result.Confidence -ge 0.5) { [Console]::WriteLine($result.Text) }
    } finally { $engine.Dispose() }
} else {
    $voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd()))
        $voice.Speak($text)
    } finally { $voice.Dispose() }
}
