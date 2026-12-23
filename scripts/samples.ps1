$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$folder = Join-Path (Split-Path $PSScriptRoot) '.runtime\samples'
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Female,
        [System.Speech.Synthesis.VoiceAge]::Adult, 0, [cultureinfo]'en-US')
    $samples = [ordered]@{
        lead = 'Lead the way.'
        polite = 'Would you be so kind as to lead the way?'
        candle = 'If the candle goes out, how will we ever find our way back?'
        proposal = "They've agreed to Vertin's proposal."
        name = 'But does that mean Vertin can leave?'
        promise = "Vertin promised that she would find a humane way to retrieve Urd's memories within one month."
        house = 'The Pax House has agreed to forgive her absence.'
        report = 'Has anyone seen the report from the Pax House?'
        control = 'Burton packed his bags and left the house.'
        greeting = "It's Vertin. Hey! Vertin!"
        button = 'Button.'
        call = 'Hey! Vertin!'
    }
    foreach ($pair in $samples.GetEnumerator()) {
        $voice.SetOutputToWaveFile((Join-Path $folder ($pair.Key + '.wav')))
        $voice.Speak($pair.Value)
        $voice.SetOutputToNull()
    }
    foreach ($pause in 250, 700) {
        $voice.SetOutputToWaveFile((Join-Path $folder "pause-$pause.wav"))
        $prompt = [System.Speech.Synthesis.PromptBuilder]::new([cultureinfo]'en-US')
        $prompt.AppendText('Lead')
        $prompt.AppendBreak([timespan]::FromMilliseconds($pause))
        $prompt.AppendText('the way.')
        $voice.Speak($prompt)
        $voice.SetOutputToNull()
    }
    $voice.Voice.Name
} finally {
    $voice.Dispose()
}
