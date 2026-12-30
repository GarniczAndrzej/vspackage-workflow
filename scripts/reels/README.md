# vsp reels: rolki 9:16 bez Resolve

Wspólny kod dla każdego joba i design systemu. Wygląd bierze się z design systemu joba. `vsp reels JOB KROK --help` opisuje krok.

## Kolejność

| krok | co robi | potem |
|---|---|---|
| `setup` | miks, przesunięcia kamer, mikrofony -> `work/recordings.json` | uzupełniasz osoby w `cams` (i `mics`) |
| `speakers` | transkrypcja z osobami -> `work/transcript_<REC>.txt` | piszesz `work/reels.json` |
| `letters`, `cut`, `gaps` | cięcie z dźwięku -> `work/pieces_<REC>.json` | przerwy i "yyy" z `gaps` dopisujesz do `trims`, znowu `cut` |
| `draft`, `hear JOB draft`, `align` | dźwięk rolek, kontrola słów, czas napisów | różnice sprawdzasz (OG23) |
| `frame --plan-only`, `framecheck`, `look`, `frame` | stały kadr i plik kamery 9:16 | oglądasz wszystkie ujęcia |
| `plan` + szkic | dane joba, potem szkic z tytułami (skill `vsp`, krok 8a) | wybrany tytuł wpisujesz jako `hook` (drugi hook, B, zostaje w `review/hooks.json`: planszę robi `vsp render` przez `hookb.py`) |
| `boards`, `plan`, `ctrl` | plansze, warstwy, napisy, klatki kontrolne | `vsp captions JOB build`, `render` |
| `vsp review plan`, `vsp render --no-check`, `loudness`, `vsp check` | render (dźwięk przez `vsp mix`, OG2) i kontrola | `vsp review JOB build` |

Transkrypcja jest przed `speakers`: przy `--rec` transkrybujesz miksy (`vsp job source JOB --add`, `vsp transcribe JOB`), przy `--source` samo źródło.

Pauzy: `cut` czyta decyzję użytkownika z `job.json` (`pauses`, OG1). `keep` zostawia pauzy, wypadają tylko zakresy wpisane w `runs` i `trims`.

## work/recordings.json

`{"folder", "recordings": {REC: {...}}}`.

- `label` nazwa w plikach, `mix` miks w `<media_dir>/Audio`, `words` źródło słów, gdy inne niż miks;
- `mics` osoba na każdy mikrofon, `red` osoba, której kwestie idą kolorem `alert` z presetu napisów;
- `files` kamery: `file`, `off` (czas kamery = czas miksu + `off`), `size`, `fps`;
- `cams` osoba -> `file` i opcjonalnie: `pick` (x twarzy 0-1, gdy na obrazie jest kilka osób), `crop_h` (część wysokości kadru), `point` ([x, y], stały punkt, gdy detektor gubi profil), `dx` (tylko z `point`), `zoom` (własna skala zbliżeń), `lut` (plik w `<job>/luts`).

## work/reels.json

`{"trims": {REC: [[od, do]]}, "style", "reels": [...]}`, czasy w sekundach miksu, kolejność od najlepszej (OG8).

- `style`: skąd wygląd, gdy inny niż design system joba: nazwa z tej samej rodziny (rodzic albo dziecko) albo zmiany pól planszy;
- rolka: `id` (małe litery), `rec`, `title`, `hook` (linie rozdziela `|`), `runs` `[osoba, od, do, [[od, do] do wycięcia]]`, `zooms` `[[od, do]]`, `text` (dokładnie to, co słychać; `SaaS{sas}` wymowa, `^` koniec napisu, `~` sklejenie, `*słowo*` wyróżnienie w napisie);
- kadr rolki, opcjonalnie: `face` `{osoba: [X, Y]}`; `eye_line` `[od, do, najchętniej]` własna wysokość oczu tej rolki (mniejsza = twarz wyżej, kadr sam się przybliża, gdy brakuje obrazu); `x` `[[osoba, od, do, X]]` inny stały X tej osoby w podanym czasie nagrania; `track` `[[od, do]]` płynne śledzenie twarzy w osi X tylko w tych ujęciach (domyślnie wyłączone, wyjątek od RL16 na wyraźną prośbę użytkownika);
- przebitka na słuchającego, opcjonalnie: `cover` `[[od, do, osoba, T]]`: obraz bez cięcia od `T` (czas miksu) na dźwięku ujęć od-do. `frame --plan-only` wypisuje `PRZESKOK` przy każdym cięciu, po którym ta sama osoba zostaje w kadrze;
- split screen na początku (na przykład seria krótkich pytań i odpowiedzi): w `work/recordings.json` przy nagraniu `"split": {"top": ["szeroki", x, y, szerokość], "bottom": ["prowadzaca", 0.7, 0.4]}`, gdzie `szeroki` to wpis w `cams` z planem ogólnym (`file`, `off`, `size`, `lut`, opcjonalnie `gain`, czyli ekspozycja przed LUT-em), liczby na górze to px źródła, na dole wysokość wycinka i linia oczu. Działa we wszystkich rolkach nagrania: pierwsze pytanie i pierwsza odpowiedź. W rolce `"split": {"to": s miksu}` kończy wcześniej, `false` wyłącza. Plansza i napisy na czas splitu: `title.split` w `system.json`;
- `hold` `{"osoba": linia oczu}` (wyjątek od RL16 na wyraźną prośbę): twarz tej osoby w każdym ujęciu w tym samym miejscu ekranu i tej samej wielkości, kadr łagodnie idzie za nią w X i Y;
- opcjonalnie: `name` `["Imię Nazwisko", "stanowisko", "osoba"]`, `hook_top`, `cap_y`, `cap_split` `"text"` (napisy dzielą się tylko tam, gdzie `^` w tekście; całe frazy zamiast podziału automatycznego), `face` `{"osoba": [x, null]}`, `edges` `[["a" albo "b", stara, nowa]]`; `centre` `"run"` (na życzenie zamiast RL16: osobny nieruchomy X na każdy ciąg ujęć tej samej osoby, z tabelą odchyłek), `end_card` (s czarnego, cichego ogona pod planszę końcową), `cap_s` (kiedy napisy wracają na zwykłą wysokość), `graphics` `true` (plansze, podpisy i zbliżenia idą z planów warstw, `plan` ich nie nadpisuje), `level` `true` (głośność mowy kawałków z różnych miejsc nagrania dorównana, najwyżej o 7 dB, tylko bez Resolve).
- jedna rolka od nowa bez ruszania pozostałych: `VSP_REELS_WORK=<folder z jedną rolką>`, potem `vsp reels JOB plan --version N --merge`, `vsp captions JOB build --only m28` i `vsp render JOB --only m28`.

## system.json design systemu

- `title`: plansza hooka, to samo pole rysuje tytuły na szkicu. `bg`, `ink`, `font`, `weight`, `size`, `line`, `pad_x`, `pad_y`, `radius` (px przy szerokości 1080), `top` (ułamek wysokości), `seconds` (domyślnie 12), `fade` (s zaniku), `captions_y` (wysokość napisów, gdy plansza stoi), `captions_all` (true: ta wysokość przez całą rolkę, napisy nie skaczą), `glide` `{"start", "seconds"}` (powrót napisów na zwykłą wysokość), `split` `{"top", "captions_y", "alert"}` (plansza i napisy, gdy rolka stoi w split screenie; `alert: false`: pytania wtedy białe). Bez `title` rolki nie mają planszy.
- `logo`: `file`, `w`, `right`, `top`, `name` (nazwa pliku; zmiana wyglądu = nowa nazwa). Dwa logo w rogach: `name` i `items`, lista `{file, h albo w, left albo right, top}` (px przy szerokości 1080, pliki PNG). `name_tag`: `script` (`NAZWISKO STANOWISKO OUT.mov --dur S --fps N`), `seconds`.
- `reels`: `zoom`, `eye_line` `[od, do, najchętniej]`, `gap_s`; domyślne w `config.json` "reels".

## Czego nie robi

- Ręcznych poprawek granic nie pilnuje: ponowne `letters` albo `cut` na gotowej rolce może przesunąć cięcia o kilka klatek. Sprawdź granice, a przy kawałkach wpisanych ręcznie nie uruchamiaj `cut`.
- Kadr jest wtopiony w plik kamery. Import tego pliku do Resolve jest niesprawdzony.
- Kamery jednego nagrania muszą mieć te same klatki na sekundę.
