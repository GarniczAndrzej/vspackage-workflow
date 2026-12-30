# graphics-kit: silnik grafik

Jeden silnik grafik dla renderu (HyperFrames, ProRes 4444 z alfą), podglądów i strony akceptu design systemu. Deterministyczny: bez zegara i losowości, jedna wstrzymana oś GSAP.

- `runtime.js`: `GraphicsKit.mount(root, items, tokens, {W, H, logo, dom})` -> oś GSAP; `GraphicsKit.KINDS` (rodzaje i pola do edycji); `GraphicsKit.span(item)`.
- Element: `{id, kind, start, end, ...}` w sekundach osi gospodarza. Każdy schodzi w ostatnich 0,3 s.

| rodzaj | pola |
|---|---|
| `lower_third` | `title`, `sub` |
| `title` | `text`, `style: "plate"` |
| `list` | `items`, `at` = czasy wejścia punktów (EF1) |
| `logo_pop` | `text` albo logo (EF2) |
| `number` | `value` |

- Tokeny z design systemu (`system.json -> graphics.tokens`): `bg`, `fg`, `accent`, `font`, `weight`, `font_file` (plik fontu do renderu), `assets` (dodatkowe pliki).
- NP6 (rules/captions.md): spacja po słowie jednoliterowym (w, z, i, a, o, u...) zamienia się przed renderem na twardą spację.
- Pasy bezpieczne 9:16 (RL1): nic w górnych 220 px i dolnych 20% kadru.

Przebieg w jobie: `vsp graphics JOB propose --add PLIK` -> (poprawki z markerów przeglądu: `vsp graphics JOB import`) -> `build` -> `render` (cache po kluczu) -> `resolve/layers.py place_layer(..., "graphics")` albo `vsp render`.

## Własny rodzaj grafiki

Rodzaje są celowo proste, bo wygląd ma wynikać z Twoich referencji. Nowy rodzaj dopisujesz w trzech miejscach: `KINDS` i `build` w `runtime.js` oraz `DEFAULT_DUR` w `scripts/vsp_layers.py`. Jeden kod działa wtedy w renderze i w podglądach.
