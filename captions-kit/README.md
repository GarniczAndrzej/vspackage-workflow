# captions-kit: silnik napisów

Jeden silnik animacji napisów dla renderu (HyperFrames 0.10.2), podglądu i strony akceptu design systemu. Preset to same dane; każda animacja jest w `runtime.js`.

- `runtime.js`: `CaptionsKit.resolve(preset, format)`, `css`, `cueHTML`, `mount(root, cues, P, {W, H, manage})` (styl, DOM, dopasowanie szerokości, jedna wstrzymana oś GSAP), `shadeCSS(P)` (cień-gradient pod napisami), `fonts(P)` (fonty do `document.fonts.load` przed `mount`: linia i wyróżnienie). Deterministyczny: bez zegara i losowości.
- `presets/`: pusty. Presety powstają z referencji (skill `nowy-design-system`). Przy każdym nowym presecie pytanie: paczka bazowa czy design system (rules/captions.md NP5).

## Preset (klucze; brakujące biorą wartości domyślne z `runtime.js -> DEFAULTS`)

| klucz | co |
|---|---|
| `font` | `family`, `weight`, `file` (plik do renderu), opcjonalnie `google` |
| `size`, `uppercase`, `letter_spacing`, `line_height`, `color`, `active`, `shadow`, `stroke` | wygląd tekstu (px w rozdzielczości formatu) |
| `active_shadow` | cień/glow tylko na słowach podświetlonych (`shadow` = stan przed; przy przejściu ta sama liczba cieni) |
| `emphasis` | słowa wyróżnione (klasa `.w.em`, pole `x` słowa w cue): `color`, `scale`; własny krój: `family`, `style` (np. `italic`), `weight`, `letter_spacing` (em), `file` (plik do renderu; podgląd bierze krój z `font.google`). Render bez `emphasis.file` przy innym kroju się zatrzymuje, a przy `style: italic` plik musi być kursywą |
| `box` | plakietka pod linią (opcjonalnie) |
| `area` | `y` (środek pasa, ułamek wysokości), `max_width`, `align` |
| `split` | podział na napisy: `max_words`, `max_chars`, `max_lines`, `line_chars`, `max_dur`, `min_dur`, `gap_break`, `hold`, `lead`, `drop_fillers`; `no_orphans` (informacyjnie: zasada NP6 działa zawsze - linia ani napis nie kończy się słowem jednoliterowym w, z, i, a, o, u..., takie słowo idzie do następnej linii; `vsp captions cues`, storyboard, strona akceptu) |
| `anim` | `line_in` rise/fade/pop/blur/drop/none, `word` highlight/reveal/pop/blur/none, `highlight` current/spoken, `word_dur` (przejście koloru słowa, s; 0 = skok; przy `word: blur` czas wejścia słowa, domyślnie 0,26), `blur_px` (rozmycie na starcie `blur`, px formatu, domyślnie 18), `lead` (opcjonalnie: nadpisuje `split.lead`), `line_out` fade/drop/none, `in_dur`, `out_dur`, `ease`, `slide_px` / `slide_dur` / `slide_ease` (wsuwanie słów, niżej) |
| `line_in: blur` | cała linia z rozmycia `blur_px` i krycia 0 do ostrości w `in_dur`, potem zwykła animacja słów |
| `word: blur` | słowo po słowie (wariant A): każde od rozmycia `blur_px` i krycia 0 do ostrości w `word_dur`, start = czas słowa minus `lead`, bez przesunięcia i skali; linia (kontener) widoczna od pierwszego słowa, słowa zostają ostre do końca linii. `highlight` tylko gdy `active` różni się od `color`. Filtr działa tylko w trakcie wejścia, potem `filter: none` (render w Chrome headless) |
| `slide_px` | przy `word: blur` i `word: reveal`: każde słowo startuje przesunięte w prawo o `slide_px` (px w 1080, skalowane krótszym bokiem formatu) i osiada w lewo w `slide_dur` s (domyślnie 0,6) z `slide_ease` (GSAP, domyślnie `expo.out`; wariant A: 60 px expo.out, B: 27 px circ.out 0,6 s). Start ruchu = start słowa (blur: czas słowa minus `lead`). Bez `slide_px` (albo 0) ruch jak dawniej |
| `line_in: drop` | cała linia naraz: krycie 0 -> 1 w `fade_dur` s (domyślnie 0,12), opada z `drop_px` px nad miejscem (px w 1080, domyślnie 26) w `drop_dur` s (0,45) z `drop_ease` (`power2.out`) |
| `emphasis.underline` | kreska pod każdym wyróżnionym słowem (`.w.em::after`), odsłaniana od lewej, kiedy słowo wchodzi: `color`, `height` i `offset` (em słowa, offset = dolna krawędź pod pudełkiem słowa), `inset`, `dur`, `delay`, `ease`; `style: "brush"` = pociągnięcie pędzlem (SVG: łuk w górę, gruby początek, zwężenie w prawo, nierówna krawędź), inaczej prosta belka |
| `shake` | `{x, y, period}`: powolne falowanie widocznej linii (px w 1080, okres w s), jeden ruch dla całej warstwy (liczony od czasu kompozycji, nowa linia go kontynuuje), dwie sinusoidy na oś, próbkowane co 1/12 s w keyframe'y (bez callbacków), ta sama klatka zawsze z tym samym przesunięciem; rusza linie `.ln`, nigdy `.cue` (to klip HyperFrames, render go wtedy gubi); np. x 2,5, y 0,8, okres 2,4 s. `null` = bez |
| `rise_px` | przy `word: reveal`: słowo wchodzi z krycia 0, przesunięte w dół o `rise_px` (px w 1080, skalowane krótszym bokiem) i osiada w `rise_dur` s (domyślnie 0,35) z `rise_ease` (domyślnie `power2.out`) (np. 36). 0 = jak dawniej |
| `shade` | cień-gradient na materiale: `enabled`, `color`, `opacity`, `height`, `side`, `ramp` (część wysokości, na której rośnie do `opacity`; 1 = cała) (osobna warstwa, trak CIEŃ NAPISÓW; nigdy pod planszą `full_frame` z grafik) |
| `formats` | nadpisania dla `9x16`, `16x9`, `1x1` |

Design system może mieć preset w `captions/<nazwa>.json` z `"base": "<preset z captions-kit>"` i tylko różnicami, a także warianty animacji (`system.json -> captions.variants`, wybór użytkownika w `captions.variant`).

## Przebieg w jobie

`vsp captions JOB cues` (słowa w czasie timeline'u z `cut/readback.json`) -> (poprawki z markerów przeglądu: `vsp captions JOB import`) -> `build` (kawałki przy pauzach > 2 s, max 60 s) -> `render` (ProRes 4444 z alfą, `--workers 4`, cache po kluczu: zmiana jednego napisu renderuje tylko jego kawałek; cień-gradient: ffmpeg, też w cache) -> `resolve/captions.py` (bin `Warstwy/Napisy`, traki CIEŃ NAPISÓW i NAPISY) -> `vsp captions JOB check`. Ads 1:1: `build`, `render`, `check` z `--format 1x1` (układ z `formats.1x1` presetu, pliki `render-1x1.json`, `pieces-1x1/`), w Resolve `place_captions(resolve, JOB, "1x1")`. Na timeline'ie warstw (z zbliżeniami) napisy stawia ta sama funkcja.
