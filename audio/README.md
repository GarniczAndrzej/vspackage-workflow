# Dźwięk: własny chain wtyczek

Bez tego folderu `vsp render` i tak robi miks i master -14 LUFS (true peak -1 dB), tylko na filtrach ffmpeg.

`vsp mix` puszcza głos i master przez Twoje wtyczki VST3 z presetu Fairlight, bez otwierania Resolve. Kod zna FabFilter (Pro-Q 4, Pro-DS), RX 12 Dialogue Isolate i Waves; wtyczki i licencje musisz mieć na swoim komputerze.

1. `vsp mix setup` - środowisko w `~/.vsp/mix-venv`.
2. `vsp mix chain PRESET.dat default` - zapisuje chain do `audio/chains/default.json` z presetu Fairlight (`~/Library/Preferences/Blackmagic Design/DaVinci Resolve/Fairlight/Presets/`).
3. `vsp mix tone PLIKI --chain default` - wzorzec barwy z kilku dobrze brzmiących nagrań (jeden plik na osobę). Bez niego chain działa bez dopasowania do głosu.

Od tej chwili nowe joby bez Resolve mają `vsp mix` włączone od startu. Pojedynczy job: `vsp mix job JOB on|off`.
