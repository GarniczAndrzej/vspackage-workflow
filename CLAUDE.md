# VSPackage - instrukcje dla agenta

"Użytkownik" to osoba, dla której montujesz: wybiera, akceptuje i zostawia uwagi.

- Przed pracą nad jobem przeczytaj `README.md` i użyj skilla `vsp`.
- Jedna wersja: main. Nowy job startuje tylko z aktualnego main (`vsp job init` to sprawdza). Zatwierdzona lekcja, zasada albo poprawka kodu trafia do main od razu, bo zasada z bocznej gałęzi nie dotrze do następnego joba.
- Decyzje i pytania zadawaj przez okno pytań (AskUserQuestion).
- Lekcje z każdej iteracji zbierasz zawsze (uwagi ze strony przeglądu zapisuje `vsp review JOB import`, pozostałe `vsp learn JOB note`). Na koniec każdej rundy `vsp learn JOB brief` i osobny wątek z pytaniem, co i gdzie zapisać: ogólna, design system czy jednorazowa (rules/README.md OG12).
- Pauzy i "yyy": pytasz na starcie każdego joba, odpowiedź trafia do `vsp job init --pauses cut|keep` (OG1). Głośności nie ruszamy w Resolve; bez Resolve robimy miks i master -14 LUFS (OG2). Gdy zasady się kłócą: kolejność na początku rules/README.md.
- Rolki, zawsze: kadr w jednym miejscu na osi X, uśrednionym ze wszystkich pozycji twarzy osoby w rolce (rules/reels.md RL16).
- Rolki, zawsze: puenta na końcu, nigdy na początku; pierwsze zdanie mówi, o czym jest rolka, i nie zdradza wniosku (rules/reels.md RL18).
- Rolki bez Resolve: cięcie z dźwięku, kadr i plansze tylko przez `vsp reels` (`scripts/reels/README.md`). Nie piszesz własnych skryptów w folderze joba; brakującą funkcję dodajesz do wspólnego kodu.
- Wszystkie materiały joba na jednym timelinie w Resolve, odstęp 320 klatek, od najlepszego (OG8).
- Sprzątasz po sobie: po każdej zaakceptowanej rundzie `vsp job clean JOB --yes`, na koniec joba `vsp job clean JOB --work --yes` (OG17).
- Job bez design systemu (`vsp job init NAZWA --no-ds`) nic nie zostawia w repozytorium, na koniec `vsp job purge`.
- Przy poprawkach z przeglądu zgłaszaj postęp na stronie: `vsp review JOB progress` i `db_write` przy każdym kroku (skill `vsp`, krok 11).
- Kod: Python, tylko biblioteka standardowa; helpery w `scripts/vsplib.py`. Stan joba zmieniaj tylko przez `vsp job`.
- Typografia w tekstach: proste cudzysłowy, dywiz zamiast myślnika, trzy kropki zamiast wielokropka.
