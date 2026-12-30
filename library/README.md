# Indeks SFX

`vsp sound JOB propose --auto` dobiera efekty dźwiękowe z pliku `library/sfx-index.json` (ścieżka: `config.json` "sfx_index"). Same dźwięki trzymaj gdziekolwiek na dysku. Indeks opisuje Twoje pliki:

```json
{"files": [{"name": "whoosh krótki", "path": "/pełna/ścieżka/whoosh.wav", "category": "whoosh", "duration": 0.8, "sync_t": 0.2}]}
```

- `category`: na nie wskazuje `sound.sfx_map` w `system.json` design systemu (zdarzenie -> kategoria).
- `duration`, `sync_t`: długość i moment najgłośniejszy, w sekundach; dźwięk trafia szczytem w zdarzenie.

Bez indeksu ten krok nie proponuje SFX, reszta działa.
