# VSPackage: montaż wideo z AI

Workflow, w którym Claude Code prowadzi montaż etapami: transkrypcja, wybór fragmentów, cięcie, napisy, grafiki, dźwięk, render i strona przeglądu z markerami w stylu frame.io. Uwagi ze strony wracają do Claude'a, który robi kolejną wersję, a na koniec pyta, które z nich zapisać jako zasady na następny raz.

Repozytorium nie zawiera żadnego gotowego wyglądu. Design system (napisy, kolory, grafiki, zbliżenia, dźwięk) powstaje z Twoich referencji skillem `nowy-design-system`.

## Podłącz to swojemu agentowi

Najprościej wklej w Claude Code na swoim komputerze:

```
Zainstaluj workflow montażu wideo z https://github.com/GarniczAndrzej/vspackage-workflow
Sklonuj go do ~/VSPackage, przeczytaj README.md i wykonaj sekcję "Kroki dla agenta".
Zanim coś zainstalujesz, pokaż mi listę i zapytaj o zgodę.
```

### Kroki dla agenta

1. **Sklonuj repozytorium.** Gdy folder `~/VSPackage` już istnieje, zapytaj użytkownika o inną lokalizację.
   ```bash
   git clone https://github.com/GarniczAndrzej/vspackage-workflow.git ~/VSPackage
   cd ~/VSPackage
   ```
2. **Odłącz kopię od oryginału.** Lekcje z jobów trafiają commitem do `main`, więc użytkownik potrzebuje własnego repozytorium. Prywatne repozytorium na GitHubie zakładasz tylko za jego zgodą; bez niego system działa lokalnie.
   ```bash
   git remote rename origin upstream
   gh repo create vspackage --private --source . --remote origin --push   # opcjonalnie
   ```
3. **Sprawdź, czego brakuje.** Porównaj wynik z sekcją "Wymagania" i pokaż użytkownikowi listę braków.
   ```bash
   python3 --version; node --version; ffmpeg -version | head -1; xcode-select -p
   ```
4. **Zainstaluj zależności** według sekcji "Instalacja", po zgodzie użytkownika. WhisperX zajmuje kilka GB razem z modelami.
5. **Sprawdź, że komenda działa.** `bin/vsp` powinno wypisać pomoc, a `bin/vsp job list` zakończyć się bez błędu.
6. **Otwórz nową rozmowę w folderze `~/VSPackage`.** Claude Code wczyta wtedy `CLAUDE.md` i skille z `.claude/skills/`: `vsp`, `nowy-design-system`, `podcast-thumbnail-copy`.
7. **Zapytaj użytkownika o pierwszy materiał**: ścieżka do nagrania, rolki czy cały odcinek, z Resolve czy bez. Dalej prowadzi skill `vsp`.

Inny agent niż Claude Code też może użyć komendy `bin/vsp`. Wskaż mu `CLAUDE.md` i `skills/vsp/SKILL.md`. Strona przeglądu z zapisem uwag wymaga artefaktów claude.ai.

## Co jest w środku

| folder | co |
|---|---|
| `bin/vsp` | jedna komenda do wszystkiego; bez argumentów pokazuje pomoc |
| `scripts/` | logika etapów (Python, biblioteka standardowa); `scripts/reels/` to rolki 9:16 bez Resolve |
| `resolve/` | skrypty uruchamiane wewnątrz DaVinci Resolve |
| `review/template.html` | **panel przeglądu**: wersje, markery, rysunek na klatce, tytuły, okładki, SRT, akcept |
| `captions-kit/`, `graphics-kit/` | silniki napisów i grafik (GSAP + HyperFrames) |
| `rules/` | zasady montażu, do których Claude zagląda przed każdym etapem |
| `design-systems/_template` | pusty szablon design systemu |
| `skills/` | instrukcje dla Claude'a: `vsp` (przebieg joba), `nowy-design-system`, `podcast-thumbnail-copy` (tytuły) |
| `glossary/` | słownik pisowni dla transkrypcji |
| `jobs/` | Twoje joby, poza gitem |

## Wymagania

System powstał i działa na macOS. Na innych systemach zwykle zadziała cięcie, render i przegląd, ale bez wykrywania twarzy (Apple Vision) i bez miksu przez wtyczki.

- Claude Code oraz konto claude.ai z artefaktami (na nich stoi strona przeglądu i jej baza uwag).
- Python 3, Node >= 22.19, ffmpeg >= 7.
- Xcode Command Line Tools (`xcode-select --install`), potrzebne do wykrywania twarzy.
- DaVinci Resolve Studio 21 tylko dla workflow `resolve`, razem z serwerem MCP, który uruchamia skrypty w Resolve.

Opcjonalnie: Cyberduck CLI (`duck`) do wysyłki na Dysk Google, konektory Magnific (stocki) i Artlist (muzyka, SFX), wtyczki audio (`audio/README.md`).

## Instalacja

Komendy uruchamiasz w folderze repozytorium.

```bash
npm install

# WhisperX wymaga Pythona < 3.14
brew install python@3.13
/opt/homebrew/opt/python@3.13/bin/python3.13 -m venv ~/.vsp/whisperx-venv
~/.vsp/whisperx-venv/bin/pip install whisperx==3.8.6

# wykrywanie twarzy i obróbka klatek
python3 -m venv ~/.vsp/data-venv
~/.vsp/data-venv/bin/pip install numpy pillow

bin/vsp
```

Przy pierwszej transkrypcji pobierają się modele z Hugging Face. Large-v3 na procesorze pracuje mniej więcej tyle, ile trwa nagranie.

Tylko do `vsp stab` (stabilizacja do tła) potrzebne jest jeszcze `~/.vsp/cv-venv` z `opencv-python-headless` i `numpy`; model opisuje nagłówek `scripts/vsp_stab.py`.

## Pierwszy job

Otwórz folder repozytorium w Claude Code i napisz na przykład: "Zrób rolki z nagrania /ścieżka/do/pliku.mp4". Skill `vsp` prowadzi dalej i zadaje pytania: który workflow, czy wycinać pauzy, jaki design system.

Bez design systemu zaczniesz od razu, a ustawienia zostaną tylko w tym jobie:

```bash
bin/vsp job init moja-rolka --no-ds --workflow hyperframes --pauses cut
```

Trzy workflow:

- `resolve`: cięcie i warstwy lądują na timelinie w DaVinci Resolve, kolor i dźwięk robisz sam;
- `hyperframes`: wszystko bez Resolve, render robi ffmpeg i HyperFrames, dźwięk wychodzi na -14 LUFS;
- `editor`: inny edytor, do przeglądu dodajesz własne rendery.

## Przebieg

`intake` -> `transcribe` -> `candidates` -> `cut` -> `readback` -> `captions`, `graphics`, `sound`, `ai` -> `assemble` -> `render` -> `review` -> `learn`

Stan joba siedzi w `jobs/<job>/job.json`, a `bin/vsp job show JOB` mówi, co jest następne. Dokładny opis kroków: `skills/vsp/SKILL.md`.

## Panel przeglądu

`vsp review JOB build` składa stronę z renderów, a Claude publikuje ją jako artefakt z bazą danych. Na stronie:

- komentujesz klatkę albo zakres i rysujesz po obrazie;
- przełączasz wersje v1, v2... i widzisz odpowiedź przy każdej uwadze;
- na szkicu wybierasz tytuł rolki albo ją odrzucasz, możesz też dodać drugi hook do testu A/B;
- zapisujesz okładkę z klatki, z wybranymi warstwami;
- pobierasz transkrypcję SRT i pliki mp4;
- śledzisz postęp poprawek;
- klikasz "Akceptuj", po czym Claude renderuje pełną jakość i wgrywa plik na Dysk Google.

Stronę można otworzyć też lokalnie przez serwer HTTP. Uwagi zostają wtedy tylko w przeglądarce, bo baza działa w artefakcie na claude.ai.

## Ustawienia

W `config.json`:

- `drive`: `remote` (folder w zapisie Cyberducka) i `username`; bez tego gotowe pliki zostają na dysku;
- `sfx_index`, `sfx_libraries`, `music_libraries`: Twoje dźwięki, format indeksu w `library/README.md`;
- `caption_fonts`: fonty dostępne w napisach; wpisz pliki, które masz u siebie;
- `check`: progi automatycznej kontroli rolek.

Nazwy własne, które transkrypcja przekręca, dopisujesz do `glossary/`.

## Jak zmieniać zasady

`rules/` to zasady startowe z prawdziwych montaży, głównie rolek i podcastów po polsku. Traktuj je jako punkt wyjścia. Etap `learn` zbiera Twoje poprawki i pyta, czy zapisać je ogólnie, w design systemie, czy pominąć. Decyzje trafiają do `rules/learned.json`, więc odrzucona propozycja nie wraca bez słowa.

## Ograniczenia

- Nie ma testów automatycznych. Wersja do udostępnienia przeszła próbny job bez Resolve: cięcie, napisy, grafiki, render i stronę przeglądu, na sztucznym materiale z gotową transkrypcją.
- Interfejs strony, zasady i komunikaty są po polsku.
- Napisy i tytuły ocenia człowiek. Transkrypcja się myli, a automatyczna kontrola sprawdza między innymi kadr i głośność, bez oceny treści.
