---
name: nowy-design-system
description: Tworzy nowy design system VSPackage (cały obraz montażu jednego rodzaju materiału - cięcie, zbliżenia, napisy, grafiki, efekty, dźwięk, AI) na podstawie referencji użytkownika, przez wywiad, stronę do akceptu w artifactcie (podglądy na ruchomym obrazie, warianty do wyboru, uwagi "co nie gra?") i `vsp ds approve`. Używaj, gdy job VSPackage zatrzymał się STOP-em (brak design systemu albo szkic), gdy użytkownik prosi o nowy design system albo design system testowy, oraz przy poprawkach design systemu przed ponownym akceptem.
---

# nowy-design-system

Design system VSPackage opisuje **cały montaż** jednego rodzaju materiału (np. `webinar-ogolny`, `podcast-solo`, `ads-mega`). Jeden folder w `design-systems/<nazwa>/`, maksymalnie jeden poziom `extends`. Ogólne zasady z `rules/` obowiązują zawsze; plik design systemu może je rozszerzyć albo uchylić, pisząc to wprost (numer zasady + dlaczego).

Komenda: `bin/vsp ds ...` (`vsp ds --help`).

## Zasady

- **Najpierw referencje, potem projekt.** Wszystko w design systemie wynika z referencji użytkownika (rolki, odcinki, jego wcześniejsze projekty w Resolve, materiały brandu). Bez referencji do danego obszaru nie wymyślasz wyglądu: prosisz o nie i czekasz. Własne pomysły bez referencji wyglądają "jak od Claude'a" i użytkownik ich nie chce. Wyjątek: design system testowy.
- **Wszystko musi być widoczne.** Każdy obszar na stronie akceptu to animowany podgląd na ruchomym obrazie z materiału, obok referencji, z której powstał. Nie sam opis.
- **Warianty do wyboru.** Gdy referencje dopuszczają kilka dróg (albo użytkownik chce wybierać), dajesz 2-4 warianty elementu z tym samym `group`; użytkownik wybiera na stronie.
- **Uwagi "co nie gra?".** Pod każdym podglądem jest pole na uwagi. Czytasz je (`vsp ds feedback`), poprawiasz i publikujesz stronę ponownie, aż nie ma uwag.
- Decyzje i pytania przez okno pytań (AskUserQuestion), rekomendacja jako pierwsza opcja, maksymalnie 4 pytania naraz.
- **Presety napisów (NP5):** każdy nowy preset to pytanie: paczka bazowa (`captions-kit/presets/`) czy design system (`<ds>/captions/`). Bez odpowiedzi proces stoi. `captions-kit` ma na start tylko silnik, bez presetów. Design system bez presetu nie przejdzie `vsp ds check` (błąd) i job stanie na napisach: preset powstaje z referencji.
- Typografia w plikach: proste cudzysłowy, dywiz, trzy kropki, "developer" przez v.

## Przebieg

### 1. Start

Przez okno pytań (jeśli nie wynika z rozmowy albo z joba): nazwa (slug), rodzaj materiału (rolki z webinaru 9:16, odcinek 16:9, Ads 9:16 + 1:1), brand, `extends`, prawdziwy czy testowy. Potem `vsp ds new NAZWA [--extends RODZIC] --description "..." [--test]`.

### 2. Referencje (prawdziwy design system: obowiązkowo)

Poproś użytkownika o referencje **dla każdego obszaru osobno** i zapisz je w `references/`:

| obszar | o jakie referencje prosisz |
|---|---|
| montaż | 1-3 gotowe materiały tego rodzaju, które mu się podobają (tempo, hook, cięcia) |
| zbliżenia | fragmenty ze zbliżeniami i jump cutami, które chce powtórzyć |
| napisy | rolki z napisami, które chce mieć (wygląd, ruch, wyróżnienia) |
| grafiki | plansze, plakietki, wyliczenia, logo z jego projektów albo cudze rolki; materiały brandu (logo, fonty, kolory) |
| efekty | przejścia, flashe, b-rolle z referencji |
| dźwięk | utwory albo linki z kierunkiem muzyki, przykłady SFX |
| AI | przykłady generacji, które mu pasują |

Źródła: folder z materiałami marki, który wskaże użytkownik (logo, fonty, kolory), projekty w Resolve (tylko odczyt albo kopia). Link do rolki: pobierz (za zgodą, z nazwą i rozmiarem pliku) do `references/`.

Analiza każdej referencji (zapis w `references/analysis.md`, z timecode'ami): klatki ffmpeg, pomiar czasu wejść i wyjść (klatka po klatce), skala i czas zbliżeń, kolory z pikseli, fonty (nazwa, skąd, licencja), układ i pasy bezpieczne. Do pomiaru ruchu pomaga podział na klatki ffmpegiem. Wartości w `system.json` mają pochodzić z pomiaru, a nie z wyczucia.

Do strony akceptu: wycinki referencji `references/ref-<id>.mp4` (kilka sekund, 360 px, bez dźwięku) albo `ref-<id>.jpg`; element wskazuje je polem `"ref": "ref-<id>"`, a strona pokazuje je obok naszego podglądu. Kadr materiału do podglądów: `references/clip-<format>.mp4` (6 s, 360 px, bez dźwięku; ruchomy obraz) i `references/frame-<format>.jpg` (zapas i plakat), logo: `references/logo.png`.

### 3. Wywiad: obszar po obszarze

Dla każdego obszaru czytasz ogólne zasady z `rules/` (żeby nie pytać o ustalone) i swoją analizę referencji, potem jedna runda pytań: co z referencji bierzemy, a co nie. Zapis od razu do plików:

| obszar | plik | ogólne zasady |
|---|---|---|
| zasady w skrócie | `README.md` | `rules/README.md` |
| montaż | `edit.md` + `system.json -> edit` | `reels.md`, `horizontal.md` |
| zbliżenia | `zooms.md` + `system.json -> zooms` | `zooms.md` |
| napisy | `captions/README.md` + `system.json -> captions` | `captions.md`, `reels.md` RL1 |
| grafiki | `graphics/` + `system.json -> graphics` | `effects.md` |
| efekty | `effects.md` + `system.json -> effects` | `effects.md` |
| dźwięk | `sound.md` + `system.json -> sound` | `effects.md` DZ1-DZ5 (głośność: OG2) |
| AI | `ai.md` + `system.json -> ai` | - |

`system.json` opisuje obszary danymi, z których strona rysuje podglądy:

| klucz | co | rodzaje (`kind`) |
|---|---|---|
| `edit` | schemat timeline'u | `reels` (hook_s, gap_frames, fps), `episode`, `ads` |
| `zooms.types[]` + `zooms.eyes[format]` + `zooms.every_s` | typy zbliżeń, punkt oczu (ułamki kadru, też `1x1` dla Ads), co ile sekund punch bez cięcia | `punch` (scale), `push` = dynamic zoom (from, to, dur, ease: linear/in/out/in-out), `jump` (scale) |
| `graphics.tokens` + `graphics.components[]` | kolory, font (`font`, `weight`, `font_file` do renderu); grafiki (silnik `graphics-kit`) | `lower_third` (title, sub), `title` (text, `style: "plate"`), `list` (items), `logo_pop` (text albo logo), `number` (value) |
| `effects.items[]` | przejścia i efekty | `cut`, `flash`, `whip`, `shake`, `broll` |
| `captions.preset` + `captions.variants[]` | preset i warianty animacji | wariant = nadpisanie presetu (`anim`, `size`, `area`...); silnik: `line_in` fade/rise/pop/blur, `word` highlight/reveal/pop/blur (`blur_px`; przy blur i reveal wsuwanie od boku `slide_px`/`slide_dur`/`slide_ease`), `line_out` fade/drop; łamanie linii zawsze bez słowa jednoliterowego na końcu (NP6); wyróżnienie własnym krojem (`emphasis.family`, `style`, `weight`, `letter_spacing`, `file`) |
| `title`, `logo`, `name_tag`, `reels` | rolki 9:16: plansza hooka (`bg`, `ink`, `font`, `weight`, `size`, `line`, `pad_x`, `pad_y`, `radius`, `top`, `seconds`, `fade`, `captions_y`, `glide`), logo w rogu, skrypt podpisu, liczby kadru i cięcia (`zoom`, `eye_line`, `gap_s`); opis: `scripts/reels/README.md` | tytuły na szkicu i plansze w `vsp reels JOB boards` |
| `sound.music_lane[]`, `sound.sfx[]`, `sound.sfx_map`, `sound.music_query` | układ traków dźwięku; kategoria SFX na zdarzenie (`lower_third`, `title`, `list_item`, `logo_pop`, `number`, `stock_in` -> kategoria z indeksu SFX); kierunek muzyki do wyszukiwania w bibliotece muzyki | odcinki muzyki (a, b, t), SFX (at, label) |
| `ai.uses[]` | kiedy Magnific | label, service, note |

Każdy element: `id`, `label`, opcjonalnie `when`, `how`, `note`, `ref` (wycinek referencji), `group` (warianty tego samego elementu do wyboru). Gdy referencja wymaga rodzaju podglądu albo animacji, której nie ma (np. inny ruch napisów), dopisujesz go: animacje napisów w `captions-kit/runtime.js` (jeden silnik dla podglądu i renderu), podglądy w `review-template.html`, grafiki w `graphics-kit/runtime.js` (jeden silnik dla renderu i tej strony). Nie przybliżasz referencji czymś podobnym bez powiedzenia o tym użytkownikowi.

Prawdziwy brand z identyfikacją wizualną: dodatkowo artifact typu **Design System** (Artifact quickstart, `intent: "other"`) na tokeny, fonty i komponenty grafik, podlinkowany w `graphics/README.md`.

Design system testowy: jedna runda pytań, materiał joba jako referencja, reszta to krótkie przykładowe wartości oznaczone jako testowe.

### 4. Strona do akceptu

1. `vsp ds check NAZWA`: zero błędów.
2. `vsp ds page NAZWA`: drukuje ścieżkę strony i mapę plików (data.json, runtime.js, ref/...).
3. Artifact: `file_path` = `design-systems/NAZWA/review/index.html`, `files` = mapa z kroku 2, przy pierwszej publikacji `capabilities: {"db": {}, "user": {}}`, `icon: "palette"`. Przy kolejnych publikacjach pod ten sam adres usuń z `files` pliki, których już nie ma (`null`).
4. Link dla użytkownika + okno pytań: "Zaakceptowałem na stronie" / "Akceptuję tutaj" / "Poprawki (uwagi na stronie)".

### 5. Uwagi i warianty

ArtifactData `get` (`collection` feedback, `doc_id` main, `out_dir` = `design-systems/NAZWA/review/db`), potem `vsp ds feedback NAZWA --from design-systems/NAZWA/review/db/feedback/main.json`: wypisuje uwagi przy elementach i zapisuje wybrane warianty (`system.json -> choices`, napisy: `captions.variant`). Poprawiasz według uwag (wracasz do referencji, gdy uwaga mówi "jak w referencji"), usuwasz niewybrane warianty, `vsp ds page` i publikacja. Powtarzasz, aż nie ma uwag.

### 6. Akcept

- Na stronie: ArtifactData `get` (`collection` approval, `doc_id` main), potem `vsp ds approve NAZWA --from .../approval/main.json` (odmawia, gdy akcept dotyczy starszej wersji strony).
- W oknie pytań: `vsp ds approve NAZWA`.
- `review/db/` usuń po akcepcie (OG5); `review/` zostaje jako zapis tego, co użytkownik zaakceptował.

### 7. Job rusza dalej

`vsp job set JOB design_system NAZWA` (intake wraca z `blocked` do `pending`), potem skill `vsp` od etapu `intake`.

## Po teście

Design systemy testowe i presety tymczasowe: pytasz użytkownika (okno pytań), czy usunąć; potem `vsp ds remove NAZWA` (odmawia, gdy design system nie jest testowy albo używa go job; `--force` tylko na wyraźne słowo użytkownika) i usunięcie tymczasowego presetu z `captions-kit/presets/`.
