# Design systemy

Jeden folder = jeden design system = cały obraz montażu: cięcie, zbliżenia, napisy, grafiki, efekty, dźwięk, AI.
Przykłady nazw: `webinar-ogolny`, `podcast-solo`, `podcast-wywiad`, `ads-<nazwa>`.

- Nowy design system powstaje tylko przez skill `nowy-design-system` (wywiad, podgląd w artifact, akcept).
- `vsp ds new NAZWA [--extends RODZIC]` kopiuje `_template/` (używa go skill).
- `extends`: maksymalnie jeden poziom. Dziecko nadpisuje tylko to, co inne.
- Job z `--ds`, którego design system nie istnieje albo nie jest zaakceptowany, stoi (`vsp job init` kończy się STOP).
- Job bez design systemu (`vsp job init NAZWA --no-ds`) ma ustawienia tylko w swoim folderze (`<job>/ds/`); niczego nie dopisuje do `design-systems/`, a na koniec jest usuwany (`vsp job purge`).
- Ogólne zasady z `rules/` obowiązują zawsze; plik design systemu może je rozszerzyć albo uchylić, pisząc to wprost.
